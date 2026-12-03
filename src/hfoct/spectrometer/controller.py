"""Arbitration, settings and reading of the spectrometer, without Qt.

:class:`SpectrometerController` serializes every driver call with the *driver
lock* (``threading.RLock``) and arbitrates who may read with the *arbitration
lock* (``threading.Condition``). The arbitration lock is never acquired while
the driver lock is held, and the driver lock is held at most 0.1 s while
waiting for a block (``poll()`` is called with ``timeout_s <= 0.1``).

``SpectrometerSession`` wraps the controller, adds the I/O thread and turns
the listener callbacks into Qt signals. Scripts use the controller directly.
"""

import enum
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from hfoct.spectrometer.calibration import Calibration, load_calibration
from hfoct.spectrometer.driver import SpectrometerDriver
from hfoct.spectrometer.errors import (
    CalibrationError,
    CommunicationError,
    LinesLostError,
    NotConnectedError,
    PreemptedError,
    ReadCancelledError,
    ReadRequestError,
    ReadTimeoutError,
    ReservationError,
    ReservationTimeoutError,
    SettingsLockedError,
    SpectrometerBusyError,
    SpectrometerError,
)
from hfoct.spectrometer.settings import (
    DEFAULT_SETTINGS,
    N_PIXELS,
    US_PER_S,
    SensorSettings,
)
from hfoct.spectrometer.timing import MAX_POLL_S, LineClock, frame_timeout_s
from hfoct.spectrometer.types import (
    COUNTS_DTYPE,
    DeviceIdentity,
    Frame,
    RawBlock,
    SpectrometerInfo,
    StreamStatus,
)

logger = logging.getLogger(__name__)

MIB = 2**20
GIB = 2**30
# Budget of the output of one read_lines() (A7): 2 GiB -> 524 288 lines of
# 2048 uint16 pixels. H16 may lower it to 1 GiB.
DEFAULT_MAX_READ_BYTES = 2 * GIB
# pylablib builds the dtype "<u{BYTESPERPIXEL}>" (IMAQ.py:527); Frame needs
# uint16 counts, so any other size means an unexpected camera file.
EXPECTED_BYTES_PER_PIXEL = 2
# Blocks copied per driver.read() in read_lines(): bounds the time the driver
# lock is held while copying (64 blocks = 26 MB with L = 100).
MAX_BLOCKS_PER_READ = 64
# Owner of the internal reservation used to disconnect.
SPECTROMETER_OWNER = "spectrometer"
FAULTED_MESSAGE = (
    "El espectrómetro está en estado FAULTED: desconéctelo y vuelva a conectar"
)
DEFAULT_RESERVE_TIMEOUT_S = 5.0

ProgressCallback = Callable[[int], None]


class StreamProfile(enum.Enum):
    """Ring sizing of a stream (A7).

    ``n_slots = clamp(ceil(buffer_s / (L·T)), min_frames, budget / bytes_per_block)``;
    when the minimum and the budget conflict, the budget wins.

    Attributes:
        buffer_s: Retention to aim for, in seconds.
        min_frames: Smallest ring, in blocks.
        budget_bytes: Largest ring, in bytes.

    """

    LIVE = (0.25, 8, 64 * MIB)
    MEASUREMENT = (5.0, 8, GIB)

    def __init__(self, buffer_s: float, min_frames: int, budget_bytes: int) -> None:
        """Unpack the member value.

        Args:
            buffer_s: Retention to aim for, in seconds.
            min_frames: Smallest ring, in blocks.
            budget_bytes: Largest ring, in bytes.

        """
        self.buffer_s = buffer_s
        self.min_frames = min_frames
        self.budget_bytes = budget_bytes

    def buffer_frames(
        self,
        settings: SensorSettings,
        lines_per_frame: int,
        bytes_per_frame: int,
        buffer_s: float | None = None,
    ) -> int:
        """Return the ring size to request.

        Args:
            settings: Settings of the stream (``ltm``).
            lines_per_frame: Lines per block (``L``).
            bytes_per_frame: Bytes of one block in the ring (``L · P · B``).
            buffer_s: Retention overriding the profile's.

        Returns:
            Number of blocks.

        """
        retention_us = round(
            (self.buffer_s if buffer_s is None else buffer_s) * US_PER_S
        )
        block_us = lines_per_frame * settings.line_time_us
        needed = -(-retention_us // block_us)  # exact integer ceil
        cap = max(1, self.budget_bytes // bytes_per_frame)
        return min(max(needed, self.min_frames), cap)


class SpectrometerListener:
    """Callbacks of :class:`SpectrometerController`. Every method is optional.

    The controller calls them from the thread where the change happens and
    never with a lock held. Any object with some of these methods works; this
    class only documents them and provides no-op defaults.
    """

    def on_state(self, state: "SpectrometerController.State") -> None:
        """Connection state changed."""

    def on_info(self, info: SpectrometerInfo | None) -> None:
        """Connected (``info``) or disconnected (``None``)."""

    def on_settings(self, settings: SensorSettings) -> None:
        """Settings effectively applied."""

    def on_owner(self, owner: str | None) -> None:
        """A reservation was granted (its owner) or released (``None``)."""

    def on_preemption_requested(self, owner: str) -> None:
        """The given owner is asked to release."""

    def on_settings_locked(self, locked: bool) -> None:
        """The settings lock changed."""

    def on_warning(self, message: str) -> None:
        """Something the user should know, in Spanish (calibration fallback)."""


Event = tuple[str, tuple[Any, ...]]


class SpectrometerController:
    """Connection, settings, reservations and reading, without Qt.

    Every method blocks in the calling thread. Reservations and streams are
    used only from the thread of their owner.

    Example:
        ``with SpectrometerController(SimulatedDriver()) as controller:``
        ``controller.connect("sim")`` and then
        ``with controller.reserve("script") as r: frame = r.read_lines(1000)``.

    """

    class State(enum.Enum):
        """Connection state."""

        DISCONNECTED = "disconnected"
        CONNECTING = "connecting"
        CONNECTED = "connected"
        FAULTED = "faulted"
        DISCONNECTING = "disconnecting"

    def __init__(
        self,
        driver: SpectrometerDriver,
        *,
        max_read_bytes: int = DEFAULT_MAX_READ_BYTES,
    ) -> None:
        """Create a disconnected controller.

        Args:
            driver: ``CobraDriver`` or ``SimulatedDriver``.
            max_read_bytes: Memory budget of one ``read_lines()`` output.

        """
        self._driver = driver
        self._clock = driver.clock
        self._max_read_bytes = max_read_bytes
        self._driver_lock = threading.RLock()
        self._cond = threading.Condition()
        self._listeners: list[object] = []
        self._listeners_lock = threading.Lock()
        # Protected by _cond.
        self._state = self.State.DISCONNECTED
        self._active: SpectrometerReservation | None = None
        self._pending: SpectrometerReservation | None = None
        self._locked_emitted = False
        self._read_lines_busy = False
        self._panel_apply_busy = False
        self._shut_down = False
        # Protected by _driver_lock (written while connecting).
        self._identity: DeviceIdentity | None = None
        self._info: SpectrometerInfo | None = None
        self._settings: SensorSettings | None = None
        self._stream: FrameStream | None = None

    # -- properties ------------------------------------------------------------

    @property
    def driver(self) -> SpectrometerDriver:
        """The driver this controller serializes."""
        return self._driver

    @property
    def state(self) -> "SpectrometerController.State":
        """Connection state."""
        return self._state

    @property
    def info(self) -> SpectrometerInfo | None:
        """Connected spectrometer, or ``None``."""
        return self._info

    @property
    def settings(self) -> SensorSettings | None:
        """Settings effectively applied, or ``None`` while disconnected."""
        return self._settings

    @property
    def owner(self) -> str | None:
        """Owner of the active reservation, or ``None``."""
        active = self._active
        return active.owner if active is not None else None

    @property
    def settings_locked(self) -> bool:
        """Whether the active reservation has ``lock_settings``."""
        active = self._active
        return active is not None and active.lock_settings

    @property
    def max_read_lines(self) -> int:
        """Largest ``read_lines()`` within the memory budget (A7)."""
        identity = self._identity
        n_pixels = identity.n_pixels if identity is not None else N_PIXELS
        return self._max_read_bytes // (n_pixels * COUNTS_DTYPE.itemsize)

    # -- listeners -------------------------------------------------------------

    def add_listener(self, listener: object) -> None:
        """Register an object with some :class:`SpectrometerListener` methods.

        Args:
            listener: The object to notify.

        """
        with self._listeners_lock:
            self._listeners.append(listener)

    def remove_listener(self, listener: object) -> None:
        """Stop notifying ``listener``; unknown listeners are ignored.

        Args:
            listener: The object registered with :meth:`add_listener`.

        """
        with self._listeners_lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def _dispatch(self, events: list[Event]) -> None:
        if not events:
            return
        with self._listeners_lock:
            listeners = list(self._listeners)
        for name, args in events:
            for listener in listeners:
                callback = getattr(listener, name, None)
                if callback is None:
                    continue
                try:
                    callback(*args)
                except Exception:
                    logger.exception("Error en el listener %s.%s", listener, name)

    def _set_state(
        self, state: "SpectrometerController.State", events: list[Event]
    ) -> None:
        self._state = state
        events.append(("on_state", (state,)))
        self._cond.notify_all()
        logger.info("Espectrómetro: %s", state.value)

    # -- connection ------------------------------------------------------------

    def __enter__(self) -> "SpectrometerController":
        """Return the controller; :meth:`shutdown` runs on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Shut down: release, disconnect and refuse further use."""
        self.shutdown()

    def list_cameras(self) -> list[str]:
        """List the available cameras.

        Returns:
            Camera identifiers, such as ``["img0"]`` or ``["sim"]``.

        """
        with self._driver_lock:
            return list(self._driver.list_cameras())

    def connect(
        self,
        camera_id: str,
        settings: SensorSettings = DEFAULT_SETTINGS,
        calibration: Calibration | str | Path | None = None,
    ) -> SpectrometerInfo:
        """Open, identify, ``init``, configure and start scanning (A4).

        Args:
            camera_id: Identifier from :meth:`list_cameras`.
            settings: Sensor settings to apply.
            calibration: A calibration, a JSON path, or ``None`` for the
                packaged default. If it is unreadable or invalid, the default
                is used and listeners get ``on_warning``.

        Returns:
            The connected spectrometer.

        Raises:
            RuntimeError: If not disconnected, or after :meth:`shutdown`.
            CommunicationError: If the grabber or the serial port fail.
            CommandRejectedError: If the camera answers ``<err>``.
            SpectrometerError: If the camera file is unexpected.

        """
        if not isinstance(settings, SensorSettings):
            msg = f"settings must be SensorSettings, got {type(settings).__name__}"
            raise TypeError(msg)
        events: list[Event] = []
        with self._cond:
            if self._shut_down:
                msg = "El controlador ya se cerró (shutdown)"
                raise RuntimeError(msg)
            if self._state is not self.State.DISCONNECTED:
                msg = f"connect() en estado {self._state.value}"
                raise RuntimeError(msg)
            self._set_state(self.State.CONNECTING, events)
        self._dispatch(events)
        events = []
        try:
            with self._driver_lock:
                identity = self._driver.open(camera_id)
                _check_identity(identity)
                applied = self._driver.configure(None, settings)
            calibration, warning = _resolve_calibration(calibration, identity.n_pixels)
        except BaseException:
            with self._driver_lock:
                self._driver.close()
            with self._cond:
                self._set_state(self.State.DISCONNECTED, events)
            self._dispatch(events)
            raise
        info = self._build_info(identity, calibration)
        with self._driver_lock:
            self._identity, self._info, self._settings = identity, info, applied
        events += [("on_info", (info,)), ("on_settings", (applied,))]
        if warning is not None:
            events.append(("on_warning", (warning,)))
        with self._cond:
            # shutdown() does not close a device that is still connecting:
            # the connecting thread checks it here, atomically.
            shut_down = self._shut_down
            if not shut_down:
                self._set_state(self.State.CONNECTED, events)
        if shut_down:
            self._close_device()
            msg = "El controlador se cerró (shutdown) mientras conectaba"
            raise RuntimeError(msg)
        self._dispatch(events)
        return info

    def _build_info(
        self, identity: DeviceIdentity, calibration: Calibration
    ) -> SpectrometerInfo:
        info = SpectrometerInfo(
            camera_id=identity.camera_id,
            model=identity.model,
            n_pixels=identity.n_pixels,
            wavelength_nm=calibration.wavelength_nm(identity.n_pixels),
            calibration=calibration.coefficients_nm,
            calibration_source=calibration.source,
            calibration_date=calibration.date,
            lines_per_frame=identity.lines_per_frame,
            bits_per_pixel=identity.bits_per_pixel,
            grabber_serial=identity.grabber_serial,
            max_read_lines=self._max_read_bytes
            // (identity.n_pixels * COUNTS_DTYPE.itemsize),
        )
        logger.info(
            "Conectado a %s (%s): L = %d, P = %d, %d bit/px, calibración: %s",
            info.camera_id,
            info.model,
            info.lines_per_frame,
            info.n_pixels,
            info.bits_per_pixel,
            info.calibration_source,
        )
        return info

    def disconnect(self, timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S) -> None:
        """Preempt the live view, stop scanning and close. Idempotent.

        Args:
            timeout_s: How long to wait for a preemptible owner to release.

        Raises:
            SpectrometerBusyError: If a non-preemptible owner (a measurement)
                holds the spectrometer.
            ReservationTimeoutError: If the preemptible owner does not release
                in time.
            RuntimeError: While connecting or disconnecting.

        """
        with self._cond:
            if self._state is self.State.DISCONNECTED:
                return
            if self._state not in {self.State.CONNECTED, self.State.FAULTED}:
                msg = f"disconnect() en estado {self._state.value}"
                raise RuntimeError(msg)
        reservation = self._reserve(
            SPECTROMETER_OWNER,
            preemptible=False,
            lock_settings=True,
            timeout_s=timeout_s,
            internal=True,
        )
        self._close_device()
        reservation.release()

    def shutdown(self, timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S) -> None:
        """Preempt, wait for the reservations, disconnect and refuse further use.

        If ``timeout_s`` expires with an active reservation, it is invalidated
        (its reads raise ``ReservationError``) and the device is closed anyway.
        Idempotent.

        Args:
            timeout_s: How long to wait for the active owner to release.

        """
        events: list[Event] = []
        deadline = time.monotonic() + timeout_s
        with self._cond:
            if self._shut_down:
                return
            self._shut_down = True
            self._pending = None
            active = self._active
            if active is not None:
                active._preemption_requested = True
                events.append(("on_preemption_requested", (active.owner,)))
            self._cond.notify_all()
        self._dispatch(events)
        events = []
        with self._cond:
            while self._active is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
            active = self._active
            if active is not None:
                logger.warning(
                    "%s no liberó el espectrómetro: se invalida su reserva",
                    active.owner,
                )
                active._invalidated = True
                active._active = False
                self._active = None
                self._owner_released(events)
            state = self._state
        self._dispatch(events)
        if state in {self.State.CONNECTED, self.State.FAULTED}:
            self._close_device()

    def _close_device(self) -> None:
        events: list[Event] = []
        with self._cond:
            self._set_state(self.State.DISCONNECTING, events)
        self._dispatch(events)
        events = []
        with self._driver_lock:
            stream = self._stream
            if stream is not None:
                stream._kill()
            self._driver.close()
            self._identity = self._info = self._settings = None
        events.append(("on_info", (None,)))
        with self._cond:
            self._set_state(self.State.DISCONNECTED, events)
        self._dispatch(events)

    # -- settings --------------------------------------------------------------

    def apply_requested(self, settings: SensorSettings) -> SensorSettings:
        """Apply a request of the panel between two reads (A3).

        Waits for a running ``read_lines()`` to finish, so a ``Frame`` never
        mixes two configurations. An open stream restarts with a new
        ``generation``.

        Args:
            settings: Settings to apply.

        Returns:
            The settings effectively applied.

        Raises:
            SettingsLockedError: If the active reservation has
                ``lock_settings``.
            NotConnectedError: If not connected.
            CommunicationError: In ``FAULTED``, or if the device fails.
            CommandRejectedError: If the camera answers ``<err>``.

        """
        _check_settings_type(settings)
        with self._cond:
            while True:
                self._check_connected()
                if self.settings_locked:
                    owner = self.owner
                    msg = f"Los parámetros están bloqueados por la reserva de {owner}"
                    raise SettingsLockedError(msg)
                if not self._read_lines_busy and not self._panel_apply_busy:
                    break
                self._cond.wait(MAX_POLL_S)
            self._panel_apply_busy = True
        try:
            return self._apply(settings)
        finally:
            with self._cond:
                self._panel_apply_busy = False
                self._cond.notify_all()

    def _apply(self, target: SensorSettings) -> SensorSettings:
        _check_settings_type(target)
        events: list[Event] = []
        error: SpectrometerError | None = None
        faulted = False
        with self._driver_lock:
            current = self._settings
            if current is None:
                msg = "El espectrómetro no está conectado"
                raise NotConnectedError(msg)
            if target == current:
                return current
            stream = self._stream
            if stream is not None:
                stream._stop_locked()
            try:
                applied = self._driver.configure(current, target)
            except SpectrometerError as configure_error:
                error, applied = configure_error, current
                faulted = not self._restore_locked(current, configure_error)
            else:
                self._settings = applied
                events.append(("on_settings", (applied,)))
                logger.info("Parámetros aplicados: %s", applied)
            if stream is not None and not faulted:
                restart_error = stream._restart_locked(applied)
                error = error or restart_error
        if faulted:
            with self._cond:
                self._set_state(self.State.FAULTED, events)
        self._dispatch(events)
        if error is not None:
            raise error
        return applied

    def _restore_locked(
        self, last_good: SensorSettings, error: SpectrometerError
    ) -> bool:
        logger.warning("Falló la configuración (%s); se restauran %s", error, last_good)
        try:
            self._driver.configure(None, last_good)
        except SpectrometerError as restore_error:
            logger.exception("Falló la restauración; el espectrómetro queda en FAULTED")
            error.add_note(
                f"La restauración también falló ({restore_error}); "
                "el espectrómetro quedó en FAULTED: desconéctelo y vuelva a conectar"
            )
            return False
        return True

    # -- arbitration -----------------------------------------------------------

    def reserve(
        self,
        owner: str,
        *,
        preemptible: bool = False,
        lock_settings: bool = False,
        timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S,
    ) -> "SpectrometerReservation":
        """Grant the exclusive reservation, preempting if needed.

        A non-preemptible request on a preemptible owner marks it (its reads
        raise ``PreemptedError``), calls ``on_preemption_requested`` and waits
        for it to release; the reservation then passes directly to this
        request.

        Args:
            owner: Name of the owner (``"live_view"``, ``"acquisition"``).
            preemptible: Whether a later non-preemptible request may take it.
            lock_settings: Block the panel requests while it is held.
            timeout_s: How long to wait for the current owner to release.

        Returns:
            The granted reservation.

        Raises:
            NotConnectedError: If not connected.
            CommunicationError: In ``FAULTED``.
            SpectrometerBusyError: If the owner is not preemptible, the
                request cannot preempt it, or another request is pending.
            ReservationTimeoutError: If the owner did not release in time.

        """
        return self._reserve(
            owner,
            preemptible=preemptible,
            lock_settings=lock_settings,
            timeout_s=timeout_s,
            internal=False,
        )

    def _reserve(
        self,
        owner: str,
        *,
        preemptible: bool,
        lock_settings: bool,
        timeout_s: float,
        internal: bool,
    ) -> "SpectrometerReservation":
        reservation = SpectrometerReservation(self, owner, preemptible, lock_settings)
        deadline = time.monotonic() + timeout_s
        events: list[Event] = []
        with self._cond:
            self._check_connected(allow_faulted=internal)
            self._enqueue(reservation, events)
        self._dispatch(events)
        events = []
        try:
            with self._cond:
                self._wait_for_grant(
                    reservation, deadline, timeout_s, events, internal=internal
                )
        finally:
            self._dispatch(events)
        logger.info("Reserva concedida a %s", owner)
        return reservation

    def _enqueue(
        self, reservation: "SpectrometerReservation", events: list[Event]
    ) -> None:
        active, pending = self._active, self._pending
        if pending is not None:
            msg = f"Ya hay un pedido de reserva pendiente de {pending.owner}"
            raise SpectrometerBusyError(msg)
        if active is not None:
            if not active.preemptible:
                msg = f"El espectrómetro está en uso por {active.owner}"
                raise SpectrometerBusyError(msg)
            if reservation.preemptible:
                msg = f"El espectrómetro está en uso por {active.owner} (preemptible)"
                raise SpectrometerBusyError(msg)
            active._preemption_requested = True
            events.append(("on_preemption_requested", (active.owner,)))
            logger.info(
                "%s pide el espectrómetro: se preempta a %s",
                reservation.owner,
                active.owner,
            )
        self._pending = reservation

    def _wait_for_grant(
        self,
        reservation: "SpectrometerReservation",
        deadline: float,
        timeout_s: float,
        events: list[Event],
        *,
        internal: bool,
    ) -> None:
        while True:
            if self._pending is not reservation:
                msg = "El pedido de reserva se canceló al cerrar el espectrómetro"
                raise NotConnectedError(msg)
            if self._active is None and not self._panel_apply_busy:
                self._grant(reservation, events)
                return
            try:
                self._check_connected(allow_faulted=internal)
            except SpectrometerError:
                self._withdraw(events)
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                holder = self._active.owner if self._active is not None else "el panel"
                self._withdraw(events)
                msg = f"{holder} no liberó el espectrómetro en {timeout_s:g} s"
                raise ReservationTimeoutError(msg)
            self._cond.wait(remaining)

    def _grant(
        self, reservation: "SpectrometerReservation", events: list[Event]
    ) -> None:
        self._pending = None
        self._active = reservation
        reservation._active = True
        events.append(("on_owner", (reservation.owner,)))
        if reservation.lock_settings != self._locked_emitted:
            self._locked_emitted = reservation.lock_settings
            events.append(("on_settings_locked", (reservation.lock_settings,)))
        self._cond.notify_all()

    def _withdraw(self, events: list[Event]) -> None:
        self._pending = None
        if self._active is None:
            self._owner_released(events)
        self._cond.notify_all()

    def _owner_released(self, events: list[Event]) -> None:
        events.append(("on_owner", (None,)))
        if self._locked_emitted:
            self._locked_emitted = False
            events.append(("on_settings_locked", (False,)))
        self._cond.notify_all()

    def _release(self, reservation: "SpectrometerReservation") -> None:
        events: list[Event] = []
        with self._cond:
            if reservation._released:
                return
            reservation._released = True
            reservation._active = False
            if self._active is reservation:
                self._active = None
                logger.info("%s liberó el espectrómetro", reservation.owner)
                if self._pending is None:
                    self._owner_released(events)
            self._cond.notify_all()
        self._dispatch(events)

    def _check_connected(self, *, allow_faulted: bool = False) -> None:
        if self._shut_down:
            msg = "El espectrómetro se cerró (shutdown)"
            raise NotConnectedError(msg)
        if self._state is self.State.CONNECTED:
            return
        if self._state is self.State.FAULTED:
            if allow_faulted:
                return
            msg = FAULTED_MESSAGE
            raise CommunicationError(msg)
        msg = "El espectrómetro no está conectado"
        raise NotConnectedError(msg)

    # -- read_lines bookkeeping --------------------------------------------------

    def _begin_read_lines(
        self, reservation: "SpectrometerReservation", cancel: threading.Event | None
    ) -> None:
        with self._cond:
            while True:
                reservation._check_usable()
                if cancel is not None and cancel.is_set():
                    msg = "Lectura cancelada"
                    raise ReadCancelledError(msg)
                if not self._panel_apply_busy:
                    break
                self._cond.wait(MAX_POLL_S)
            self._read_lines_busy = True

    def _end_read_lines(self) -> None:
        with self._cond:
            self._read_lines_busy = False
            self._cond.notify_all()


def _check_settings_type(settings: object) -> None:
    if not isinstance(settings, SensorSettings):
        msg = f"settings must be SensorSettings, got {type(settings).__name__}"
        raise TypeError(msg)


def _check_identity(identity: DeviceIdentity) -> None:
    if identity.n_pixels != N_PIXELS:
        msg = (
            f"Archivo de cámara inesperado: {identity.n_pixels} píxeles por línea "
            f"(se esperan {N_PIXELS})"
        )
        raise SpectrometerError(msg)
    if identity.bytes_per_pixel != EXPECTED_BYTES_PER_PIXEL:
        msg = (
            f"Archivo de cámara inesperado: {identity.bytes_per_pixel} bytes por "
            f"píxel (se esperan {EXPECTED_BYTES_PER_PIXEL})"
        )
        raise SpectrometerError(msg)
    if identity.lines_per_frame < 1:
        msg = (
            f"Archivo de cámara inesperado: {identity.lines_per_frame} líneas "
            "por bloque"
        )
        raise SpectrometerError(msg)


def _resolve_calibration(
    calibration: Calibration | str | Path | None, n_pixels: int
) -> tuple[Calibration, str | None]:
    if calibration is None:
        return load_calibration(n_pixels=n_pixels), None
    try:
        if not isinstance(calibration, Calibration):
            calibration = load_calibration(calibration, n_pixels=n_pixels)
        calibration.validate(n_pixels)
    except CalibrationError as error:
        warning = f"Calibración inválida ({error}); se usa la calibración por defecto"
        logger.warning(warning)
        return load_calibration(n_pixels=n_pixels), warning
    return calibration, None


class SpectrometerReservation:
    """Exclusive and temporary right to read the spectrometer.

    Used as a context manager in the owner's thread; leaving the ``with``
    releases it. Its properties never block.
    """

    def __init__(
        self,
        controller: SpectrometerController,
        owner: str,
        preemptible: bool,
        lock_settings: bool,
    ) -> None:
        """Create a reservation; only :meth:`SpectrometerController.reserve` does.

        Args:
            controller: The controller that grants it.
            owner: Name of the owner.
            preemptible: Whether a non-preemptible request may take it.
            lock_settings: Whether it blocks the panel requests.

        """
        self._controller = controller
        self._owner = owner
        self._preemptible = preemptible
        self._lock_settings = lock_settings
        self._active = False
        self._released = False
        self._invalidated = False
        self._preemption_requested = False
        self._stream: FrameStream | None = None

    def __enter__(self) -> "SpectrometerReservation":
        """Return the reservation."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Release the reservation."""
        self.release()

    @property
    def owner(self) -> str:
        """Name of the owner."""
        return self._owner

    @property
    def preemptible(self) -> bool:
        """Whether a non-preemptible request may take it."""
        return self._preemptible

    @property
    def lock_settings(self) -> bool:
        """Whether it blocks the panel requests and may apply settings."""
        return self._lock_settings

    @property
    def active(self) -> bool:
        """Granted and neither released nor invalidated."""
        return self._active and not self._invalidated

    @property
    def preemption_requested(self) -> bool:
        """Another owner asked for the spectrometer: stop reading and release."""
        return self._preemption_requested

    @property
    def info(self) -> SpectrometerInfo | None:
        """Connected spectrometer."""
        return self._controller.info

    @property
    def settings(self) -> SensorSettings | None:
        """Settings effectively applied."""
        return self._controller.settings

    @property
    def max_read_lines(self) -> int:
        """Largest ``read_lines()`` within the memory budget (A7)."""
        return self._controller.max_read_lines

    def _check_usable(self) -> None:
        if self._invalidated:
            msg = (
                f"La reserva de {self._owner} fue invalidada al cerrar el espectrómetro"
            )
            raise ReservationError(msg)
        if not self._active:
            msg = f"La reserva de {self._owner} ya fue liberada"
            raise ReservationError(msg)
        if self._controller.state is SpectrometerController.State.FAULTED:
            msg = FAULTED_MESSAGE
            raise CommunicationError(msg)
        if self._preemption_requested:
            msg = f"La reserva de {self._owner} fue preemptada: hay que liberarla"
            raise PreemptedError(msg)

    def _check_no_stream(self) -> None:
        stream = self._stream
        if stream is not None and not stream.closed:
            msg = "La reserva ya tiene un stream abierto"
            raise ReservationError(msg)

    def apply_settings(self, settings: SensorSettings) -> SensorSettings:
        """Apply settings with the sequence of A3; restarts an open stream.

        Args:
            settings: Settings to apply.

        Returns:
            The settings effectively applied.

        Raises:
            ReservationError: Without ``lock_settings``, or if released.
            PreemptedError: If preempted.
            CommunicationError: If the device fails or is ``FAULTED``.
            CommandRejectedError: If the camera answers ``<err>``.

        """
        self._check_usable()
        if not self._lock_settings:
            msg = "apply_settings() requiere una reserva con lock_settings=True"
            raise ReservationError(msg)
        return self._controller._apply(settings)

    def open_stream(
        self,
        profile: StreamProfile = StreamProfile.LIVE,
        *,
        buffer_s: float | None = None,
    ) -> "FrameStream":
        """Start the grabber on a ring sized with A7.

        Args:
            profile: Ring sizing.
            buffer_s: Retention overriding the profile's, in seconds.

        Returns:
            The open stream.

        Raises:
            ReservationError: If a stream is already open, or if released.
            PreemptedError: If preempted.
            CommunicationError: If the grabber fails.

        """
        self._check_usable()
        self._check_no_stream()
        stream = FrameStream(self._controller, self, profile, buffer_s)
        stream._open()
        self._stream = stream
        return stream

    def read_lines(  # noqa: PLR0913
        self,
        n_lines: int,
        *,
        frame_timeout_s: float | None = None,
        cancel: threading.Event | None = None,
        progress: ProgressCallback | None = None,
        allow_loss: bool = False,
    ) -> Frame:
        """Read ``n_lines`` consecutive lines from now (A5).

        Opens a temporary ``MEASUREMENT`` stream, reads ``ceil(N / L)`` blocks
        and returns the first ``N`` lines. Panel requests wait until it
        finishes.

        Args:
            n_lines: Lines to read, from 1 to ``max_read_lines``.
            frame_timeout_s: Longest wait for each block; by default
                ``max(1 s, 3 · L · ltm)``.
            cancel: Event that aborts the read within 0.1 s.
            progress: Called with the lines read so far after each copy.
            allow_loss: Keep reading until ``N`` real lines when the ring
                overwrites some; gaps show in ``line_times_s`` and
                ``Frame.lost_lines``. Never pads.

        Returns:
            The lines, with their times and the lines lost.

        Raises:
            ReadRequestError: If ``n_lines`` is invalid.
            ReservationError: If a stream is open, or if released.
            ReadTimeoutError: If a block does not arrive in time.
            ReadCancelledError: If ``cancel`` is set.
            LinesLostError: If lines were lost and ``allow_loss`` is false.
            PreemptedError: If preempted.
            CommunicationError: If the grabber fails.

        """
        max_lines = self.max_read_lines
        if isinstance(n_lines, bool) or not isinstance(n_lines, int | np.integer):
            msg = f"n_lines debe ser un entero (se recibió {n_lines!r})"
            raise ReadRequestError(msg)
        if not 1 <= n_lines <= max_lines:
            msg = f"n_lines debe estar entre 1 y {max_lines} (se recibió {n_lines})"
            raise ReadRequestError(msg)
        self._check_usable()
        self._check_no_stream()
        controller = self._controller
        controller._begin_read_lines(self, cancel)
        try:
            with self.open_stream(StreamProfile.MEASUREMENT) as stream:
                return stream._read_lines(
                    int(n_lines),
                    frame_timeout_s,
                    cancel,
                    progress,
                    allow_loss=allow_loss,
                )
        finally:
            controller._end_read_lines()

    def release(self) -> None:
        """Close the stream, release and notify ``on_owner``. Idempotent."""
        stream = self._stream
        if stream is not None:
            stream.close()
        self._controller._release(self)


class FrameStream:
    """Continuous acquisition of the grabber on the ring (A5).

    A context manager used only by the owner's thread. The I/O thread may
    restart it with the driver lock held (A3, step 6): the ring, the line
    indices and the anchor start again and ``generation`` grows.
    """

    def __init__(
        self,
        controller: SpectrometerController,
        reservation: SpectrometerReservation,
        profile: StreamProfile,
        buffer_s: float | None,
    ) -> None:
        """Create a stream; only :meth:`SpectrometerReservation.open_stream` does.

        Args:
            controller: Owner of the driver.
            reservation: Reservation that opened it.
            profile: Ring sizing.
            buffer_s: Retention overriding the profile's.

        """
        identity = controller._identity
        if identity is None:
            msg = "El espectrómetro no está conectado"
            raise NotConnectedError(msg)
        self._controller = controller
        self._driver = controller._driver
        self._clock_source = controller._clock
        self._reservation = reservation
        self._profile = profile
        self._buffer_s = buffer_s
        self._lines_per_frame = identity.lines_per_frame
        self._bytes_per_frame = (
            identity.lines_per_frame * identity.n_pixels * identity.bytes_per_pixel
        )
        self._n_pixels = identity.n_pixels
        # State protected by the driver lock.
        self._settings: SensorSettings = DEFAULT_SETTINGS
        self._line_clock = LineClock(1.0, self._lines_per_frame)
        self._n_slots = 0
        self._last = -1
        self._last_seen_m = 0
        self._generation = -1
        self._running = False
        self._closed = False
        self._error: SpectrometerError | None = None
        self._sequence = 0
        self._pending_lost = 0
        self._lost_total = 0
        self._skipped_total = 0
        self._grabber_lost_base = 0
        self._grabber_lost = 0

    def __enter__(self) -> "FrameStream":
        """Return the stream."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the stream."""
        self.close()

    # -- properties ------------------------------------------------------------

    @property
    def lines_per_frame(self) -> int:
        """Lines per block (``L``)."""
        return self._lines_per_frame

    @property
    def buffer_frames(self) -> int:
        """Real ring size, in blocks."""
        return self._n_slots

    @property
    def hold_time_s(self) -> float:
        """Ring retention: ``buffer_frames · L · ltm``."""
        return self._n_slots * self._settings.block_period_s(self._lines_per_frame)

    @property
    def settings(self) -> SensorSettings:
        """Settings of the current generation."""
        return self._settings

    @property
    def generation(self) -> int:
        """Restarts since the stream opened, from 0."""
        return self._generation

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` ran."""
        return self._closed

    # -- life cycle (driver lock) ----------------------------------------------------

    def _open(self) -> None:
        controller = self._controller
        with controller._driver_lock:
            if controller._stream is not None:
                msg = "Ya hay un stream abierto en el espectrómetro"
                raise ReservationError(msg)
            settings = controller._settings
            if settings is None:
                msg = "El espectrómetro no está conectado"
                raise NotConnectedError(msg)
            self._grabber_lost_base = self._driver.grabber_lost_frames()
            self._start_locked(settings)
            controller._stream = self
        logger.debug(
            "Stream %s abierto: %d bloques, %.3f s de retención",
            self._profile.name,
            self._n_slots,
            self.hold_time_s,
        )

    def _start_locked(self, settings: SensorSettings) -> None:
        requested = self._profile.buffer_frames(
            settings, self._lines_per_frame, self._bytes_per_frame, self._buffer_s
        )
        actual = self._driver.start_acquisition(requested)
        if actual < requested:
            logger.warning(
                "El ring quedó con %d bloques de %d pedidos: retiene %.3f s",
                actual,
                requested,
                actual * settings.block_period_s(self._lines_per_frame),
            )
        self._settings = settings
        self._n_slots = actual
        self._line_clock = LineClock.for_settings(settings, self._lines_per_frame)
        self._last = -1
        self._last_seen_m = 0
        self._generation += 1
        self._running = True
        self._error = None

    def _stop_locked(self) -> None:
        if not self._running:
            return
        self._running = False
        try:
            self._driver.stop_acquisition()
        except SpectrometerError:
            logger.exception("Error al detener el grabber")

    def _restart_locked(self, settings: SensorSettings) -> SpectrometerError | None:
        if self._closed:
            return None
        try:
            self._start_locked(settings)
        except SpectrometerError as error:
            logger.exception("No se pudo reiniciar el stream")
            self._error = error
            return error
        logger.debug("Stream reiniciado: generation %d", self._generation)
        return None

    def _kill(self) -> None:
        self._stop_locked()
        self._closed = True
        if self._controller._stream is self:
            self._controller._stream = None

    def close(self) -> None:
        """Stop the grabber. Idempotent."""
        if self._closed:
            return
        with self._controller._driver_lock:
            self._kill()
        logger.debug("Stream %s cerrado", self._profile.name)

    # -- reading -------------------------------------------------------------------

    def status(self) -> StreamStatus:
        """Return the counters of the stream without calling the driver.

        ``lost_lines_total`` and ``skipped_lines_total`` are exact.
        ``acquired_frames``, ``unread_frames``, ``fill_ratio`` and
        ``grabber_lost_frames`` are the values seen by the last read.

        Returns:
            The status.

        """
        n_slots = self._n_slots
        unread = max(0, min(n_slots, self._last_seen_m - 1 - self._last))
        return StreamStatus(
            lines_per_frame=self._lines_per_frame,
            buffer_frames=n_slots,
            hold_time_s=self.hold_time_s,
            acquired_frames=self._last_seen_m,
            unread_frames=unread,
            fill_ratio=unread / n_slots if n_slots else 0.0,
            lost_lines_total=self._lost_total,
            skipped_lines_total=self._skipped_total,
            grabber_lost_frames=self._grabber_lost,
        )

    def _check_readable(self, cancel: threading.Event | None) -> None:
        if self._closed:
            msg = "El stream está cerrado"
            raise ReservationError(msg)
        self._reservation._check_usable()
        if cancel is not None and cancel.is_set():
            msg = "Lectura cancelada"
            raise ReadCancelledError(msg)

    def _check_running_locked(self) -> None:
        if self._closed:
            msg = "El stream está cerrado"
            raise ReservationError(msg)
        if self._error is not None:
            msg = f"El stream se detuvo ({self._error}): hay que cerrarlo y reabrirlo"
            raise CommunicationError(msg) from self._error
        if not self._running:
            msg = "El grabber no está adquiriendo"
            raise CommunicationError(msg)

    def _poll_locked(self, timeout_s: float) -> int:
        acquired = self._driver.poll(timeout_s)
        observed_at = self._clock_source.now()
        if acquired > self._last_seen_m:
            self._last_seen_m = acquired
            self._line_clock.observe(acquired, observed_at)
        return acquired

    def _update_grabber_lost_locked(self) -> None:
        lost = self._driver.grabber_lost_frames() - self._grabber_lost_base
        if lost > self._grabber_lost:
            logger.warning("El grabber informa %d bloques perdidos (LOST_FRAMES)", lost)
            self._grabber_lost = lost

    def _timeout(
        self, timeout_s: float, *, explicit: bool, all_lost: bool = False
    ) -> ReadTimeoutError:
        block_s = self._settings.block_period_s(self._lines_per_frame)
        msg = f"No llegó un bloque en {timeout_s:g} s (bloque de {block_s:g} s)"
        if all_lost:
            msg = (
                f"En {timeout_s:g} s llegaron bloques pero se perdieron todos: "
                f"la lectura no alcanza al grabber (el ring retiene "
                f"{self.hold_time_s:g} s)"
            )
        if explicit and timeout_s < block_s and not all_lost:
            logger.debug(msg)
        else:
            logger.warning(msg)
        return ReadTimeoutError(msg)

    def read_latest(
        self, timeout_s: float | None = None, cancel: threading.Event | None = None
    ) -> Frame:
        """Return the newest block, discarding the older unread ones.

        A ``ReadTimeoutError`` with ``timeout_s`` shorter than the block
        period is the normal use of a polling loop and is logged at
        ``DEBUG``.

        Args:
            timeout_s: Longest wait; by default ``max(1 s, 3 · L · ltm)``.
            cancel: Event that aborts the wait within 0.1 s.

        Returns:
            A ``Frame`` of ``L`` lines.

        Raises:
            ReadTimeoutError: If no block arrives in time; the stream stays
                open.
            ReadCancelledError: If ``cancel`` is set.
            PreemptedError: If the reservation was preempted.
            ReservationError: If the stream or the reservation were closed.
            CommunicationError: If the grabber fails.

        """
        clock = self._clock_source
        explicit = timeout_s is not None
        generation: int | None = None
        deadline = wait_s = 0.0
        while True:
            self._check_readable(cancel)
            with self._controller._driver_lock:
                self._check_running_locked()
                if generation != self._generation:
                    # A restart gives the default timeout of the new settings;
                    # an explicit timeout keeps its original deadline.
                    if generation is None or not explicit:
                        wait_s = (
                            timeout_s
                            if timeout_s is not None
                            else frame_timeout_s(self._settings, self._lines_per_frame)
                        )
                        deadline = clock.now() + wait_s
                    generation = self._generation
                frame = self._step_latest_locked(deadline)
                if frame is not None:
                    return frame
                timed_out = clock.now() >= deadline
            if timed_out:
                raise self._timeout(
                    wait_s, explicit=explicit, all_lost=self._pending_lost > 0
                )

    def _step_latest_locked(self, deadline: float) -> Frame | None:
        generation = self._generation
        remaining = deadline - self._clock_source.now()
        acquired = self._poll_locked(min(MAX_POLL_S, max(0.0, remaining)))
        if acquired - 1 <= self._last:
            return None
        lines_per_frame = self._lines_per_frame
        oldest = max(0, acquired - self._n_slots + 1)
        first_wanted = self._last + 1
        lost_blocks = max(0, oldest - first_wanted)
        newest = acquired - 1
        skipped_blocks = newest - max(first_wanted, oldest)
        raw = self._driver.read(newest, acquired)
        if self._generation != generation:
            return None  # restarted during the copy: wait on the new ring
        safe_first = max(0, self._poll_locked(0.0) - self._n_slots + 1)
        self._last = newest
        self._skipped_total += skipped_blocks * lines_per_frame
        intact = (
            raw.first_frame == newest
            and raw.lines.shape[0] == lines_per_frame
            and newest >= safe_first
        )
        if not intact:
            lost_blocks += 1
        lost_lines = lost_blocks * lines_per_frame
        self._lost_total += lost_lines
        self._pending_lost += lost_lines
        if lost_lines:
            logger.warning("Se perdieron %d líneas en el ring", lost_lines)
        if not intact:
            return None
        frame = Frame(
            lines=raw.lines,
            line_times_s=self._line_clock.line_end_times_s(
                newest * lines_per_frame, lines_per_frame
            ),
            settings=self._settings,
            lost_lines=self._pending_lost,
            sequence=self._sequence,
        )
        self._pending_lost = 0
        self._sequence += 1
        self._update_grabber_lost_locked()
        return frame

    def _read_lines(
        self,
        n_lines: int,
        frame_timeout: float | None,
        cancel: threading.Event | None,
        progress: ProgressCallback | None,
        *,
        allow_loss: bool,
    ) -> Frame:
        clock = self._clock_source
        lines_per_frame = self._lines_per_frame
        n_blocks = -(-n_lines // lines_per_frame)
        out = np.empty((n_blocks * lines_per_frame, self._n_pixels), dtype=COUNTS_DTYPE)
        ranges: list[tuple[int, int]] = []
        wait_s = (
            frame_timeout
            if frame_timeout is not None
            else frame_timeout_s(self._settings, lines_per_frame)
        )
        generation = self._generation
        filled = lost_lines = 0
        losing = False  # blocks arrive but are lost since the last copy
        deadline = clock.now() + wait_s
        while filled < n_blocks:
            self._check_readable(cancel)
            with self._controller._driver_lock:
                self._check_running_locked()
                if self._generation != generation:
                    msg = "El stream se reinició durante read_lines()"
                    raise CommunicationError(msg)
                copied, lost = self._step_lines_locked(
                    out, filled, n_blocks, deadline, ranges
                )
            if lost:
                losing = True
                lost_lines += lost * lines_per_frame
                self._lost_total += lost * lines_per_frame
                logger.warning(
                    "Se perdieron %d líneas en read_lines()", lost * lines_per_frame
                )
                if not allow_loss:
                    msg = (
                        f"Se perdieron {lost_lines} líneas: el ring retiene "
                        f"{self.hold_time_s:g} s y la lectura no llegó a tiempo"
                    )
                    raise LinesLostError(msg, lost_lines=lost_lines)
            if copied:
                losing = False
                filled += copied
                deadline = clock.now() + wait_s
                if progress is not None:
                    progress(min(filled * lines_per_frame, n_lines))
            elif clock.now() >= deadline:
                raise self._timeout(wait_s, explicit=False, all_lost=losing)
        return self._lines_frame(out, n_lines, ranges, lost_lines)

    def _step_lines_locked(
        self,
        out: np.ndarray,
        filled: int,
        n_blocks: int,
        deadline: float,
        ranges: list[tuple[int, int]],
    ) -> tuple[int, int]:
        remaining = deadline - self._clock_source.now()
        acquired = self._poll_locked(min(MAX_POLL_S, max(0.0, remaining)))
        if acquired - 1 <= self._last:
            return 0, 0
        oldest = max(0, acquired - self._n_slots + 1)
        first = max(self._last + 1, oldest)
        lost = first - (self._last + 1)
        stop = min(acquired, first + n_blocks - filled, first + MAX_BLOCKS_PER_READ)
        raw = self._driver.read(first, stop)
        safe_first = max(0, self._poll_locked(0.0) - self._n_slots + 1)
        copy = _CopyResult.split(raw, first, stop, safe_first, self._lines_per_frame)
        self._last = copy.last
        if copy.count == 0:
            return 0, lost + copy.lost
        line = self._lines_per_frame
        offset = (copy.first - raw.first_frame) * line
        out[filled * line : (filled + copy.count) * line] = raw.lines[
            offset : offset + copy.count * line
        ]
        ranges.append((copy.first, copy.count))
        return copy.count, lost + copy.lost

    def _lines_frame(
        self,
        out: np.ndarray,
        n_lines: int,
        ranges: list[tuple[int, int]],
        lost_lines: int,
    ) -> Frame:
        line = self._lines_per_frame
        with self._controller._driver_lock:
            times = np.concatenate(
                [
                    self._line_clock.line_end_times_s(b * line, c * line)
                    for b, c in ranges
                ]
            )[:n_lines]
            self._update_grabber_lost_locked()
            frame = Frame(
                lines=out[:n_lines],
                line_times_s=times,
                settings=self._settings,
                lost_lines=lost_lines,
                sequence=self._sequence,
            )
            self._sequence += 1
        return frame


@dataclass(frozen=True)
class _CopyResult:
    """Intact part of a ``driver.read(first, stop)`` (A5).

    Blocks ``[first, raw.first_frame)`` were overwritten before the copy, and
    blocks before ``safe_first`` may have been overwritten during the copy
    (post-copy verification): both count as lost.

    Attributes:
        first: First intact block.
        count: Intact blocks.
        lost: Blocks lost among the requested ones.
        last: Last block handled, the new ``last`` of the stream.

    """

    first: int
    count: int
    lost: int
    last: int

    @classmethod
    def split(
        cls, raw: RawBlock, first: int, stop: int, safe_first: int, lines_per_frame: int
    ) -> "_CopyResult":
        got = raw.lines.shape[0] // lines_per_frame
        if got == 0:
            return cls(first=stop, count=0, lost=max(0, stop - first), last=stop - 1)
        drop = min(got, max(0, safe_first - raw.first_frame))
        return cls(
            first=raw.first_frame + drop,
            count=got - drop,
            lost=raw.first_frame - first + drop,
            last=raw.first_frame + got - 1,
        )

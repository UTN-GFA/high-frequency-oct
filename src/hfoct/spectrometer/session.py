"""ViewModel of the spectrometer: the I/O thread and the Qt signals.

:class:`SpectrometerSession` wraps :class:`SpectrometerController`. It reuses
its state, turns its listener callbacks into Qt signals and runs the panel
operations (list, connect, disconnect and apply the requested settings) in an
I/O thread, so the interface never blocks. Reading stays in the threads of the
reservation owners, as in the controller.

Signals are emitted from the thread where the change happens; Qt queues them
to the receivers that live in the interface thread.
"""

import logging
import threading
import weakref
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot

from hfoct.spectrometer.calibration import Calibration
from hfoct.spectrometer.controller import (
    DEFAULT_RESERVE_TIMEOUT_S,
    SpectrometerController,
    SpectrometerReservation,
)
from hfoct.spectrometer.driver import SpectrometerDriver
from hfoct.spectrometer.errors import (
    CommunicationError,
    NotConnectedError,
    SettingsLockedError,
    SpectrometerBusyError,
)
from hfoct.spectrometer.settings import DEFAULT_SETTINGS, SensorSettings
from hfoct.spectrometer.types import SpectrometerInfo

logger = logging.getLogger(__name__)

# The Cobra takes 30 s to boot (Manual Cobra, Table 6).
BOOT_REMINDER = "Si el equipo se acaba de encender, espere 30 s a que arranque."
DISCARDED_REQUEST_MESSAGE = (
    "Se descartó el cambio de parámetros pendiente: los parámetros quedaron "
    "bloqueados por la reserva de {owner}."
)

CalibrationSpec = Calibration | str | Path | None


class SpectrometerSession(QObject):
    """Observable state of the spectrometer, with its I/O thread.

    Lives in the interface thread. ``refresh_cameras()``, ``connect_camera()``,
    ``disconnect_camera()`` and ``request_settings()`` never block: the I/O
    thread runs them. ``reserve()`` is for the worker threads of the owners.

    Signals:
        stateChanged(State): The connection state changed.
        camerasChanged(list): New list of cameras.
        infoChanged(object): Connected (``SpectrometerInfo``) or disconnected
            (``None``).
        settingsChanged(object): Settings effectively applied (``SensorSettings``);
            while disconnected, the ones that will be applied on connecting.
        ownerChanged(object): A reservation was granted (its owner) or
            released (``None``).
        preemptionRequested(str): The given owner is asked to release.
        settingsLockedChanged(bool): The settings lock changed.
        errorOccurred(str): Error or warning for the user, in Spanish.

    """

    State = SpectrometerController.State
    """Connection state; the same enum as the controller's."""

    stateChanged = Signal(object)
    camerasChanged = Signal(list)
    infoChanged = Signal(object)
    settingsChanged = Signal(object)
    ownerChanged = Signal(object)
    preemptionRequested = Signal(str)
    settingsLockedChanged = Signal(bool)
    errorOccurred = Signal(str)

    # Requests to the I/O worker (queued connections).
    _refreshRequested = Signal()
    _connectRequested = Signal(str)
    _disconnectRequested = Signal()
    _applyRequested = Signal()

    def __init__(
        self,
        driver: SpectrometerDriver | SpectrometerController,
        *,
        settings: SensorSettings = DEFAULT_SETTINGS,
        calibration: CalibrationSpec = None,
        parent: QObject | None = None,
    ) -> None:
        """Create a disconnected session and start its I/O thread.

        Args:
            driver: ``CobraDriver`` or ``SimulatedDriver``, or a controller
                already built around one.
            settings: Settings to apply on connecting (from the preferences).
            calibration: Calibration for the next connection: an object, a
                JSON path or ``None`` for the packaged default.
            parent: Qt parent.

        Raises:
            TypeError: If ``settings`` is not a ``SensorSettings``.

        """
        super().__init__(parent)
        _check_settings(settings)
        if isinstance(driver, SpectrometerController):
            self._controller = driver
        else:
            self._controller = SpectrometerController(driver)
        self._desired = settings
        self._calibration: CalibrationSpec = calibration
        self._cameras: list[str] = []
        self._error_message = ""
        self._pending_lock = threading.Lock()
        self._pending_settings: SensorSettings | None = None
        self._connect_queued = False
        self._shut_down = False

        self._listener = _ControllerListener(self)
        self._controller.add_listener(self._listener)

        self._thread = QThread()
        self._thread.setObjectName("spectrometer-io")
        self._worker = _IoWorker(self)
        self._worker.moveToThread(self._thread)
        self._refreshRequested.connect(self._worker.refresh_cameras)
        self._connectRequested.connect(self._worker.connect_camera)
        self._disconnectRequested.connect(self._worker.disconnect_camera)
        self._applyRequested.connect(self._worker.apply_pending)
        self._thread.start()

    # -- properties ------------------------------------------------------------

    @property
    def controller(self) -> SpectrometerController:
        """The wrapped controller (for listeners and diagnostics)."""
        return self._controller

    @property
    def state(self) -> "SpectrometerController.State":
        """Connection state."""
        return self._controller.state

    @property
    def cameras(self) -> list[str]:
        """Result of the last ``refresh_cameras()``."""
        return list(self._cameras)

    @property
    def info(self) -> SpectrometerInfo | None:
        """Connected spectrometer, or ``None``."""
        return self._controller.info

    @property
    def settings(self) -> SensorSettings:
        """Settings applied; while disconnected, the ones to apply on connecting."""
        applied = self._controller.settings
        return applied if applied is not None else self._desired

    @property
    def owner(self) -> str | None:
        """Owner of the active reservation, or ``None``."""
        return self._controller.owner

    @property
    def settings_locked(self) -> bool:
        """Whether the active reservation has ``lock_settings``."""
        return self._controller.settings_locked

    @property
    def error_message(self) -> str:
        """Last message sent with ``errorOccurred``."""
        return self._error_message

    @property
    def calibration(self) -> CalibrationSpec:
        """Calibration used by the next connection (object, path or ``None``)."""
        return self._calibration

    @calibration.setter
    def calibration(self, calibration: CalibrationSpec) -> None:
        self._calibration = calibration

    # -- operations of the interface thread -------------------------------------

    def refresh_cameras(self) -> None:
        """List the cameras in the I/O thread; the result arrives by ``camerasChanged``.

        Raises:
            RuntimeError: After :meth:`shutdown`.

        """
        self._check_alive()
        self._refreshRequested.emit()

    def connect_camera(self, camera_id: str) -> None:
        """Connect in the I/O thread with ``settings`` and the calibration (A4).

        Failures arrive by ``errorOccurred``; the state goes back to
        ``DISCONNECTED``.

        Args:
            camera_id: Identifier from ``cameras``.

        Raises:
            RuntimeError: If not disconnected, a connection is already queued,
                or after :meth:`shutdown`.

        """
        self._check_alive()
        state = self.state
        if state is not self.State.DISCONNECTED or self._connect_queued:
            msg = f"connect_camera() en estado {state.value}"
            raise RuntimeError(msg)
        self._connect_queued = True
        self._connectRequested.emit(camera_id)

    def disconnect_camera(self) -> None:
        """Preempt the live view, stop scanning and close, in the I/O thread.

        Does nothing while disconnected.

        Raises:
            SpectrometerBusyError: If a measurement (a reservation with
                ``lock_settings``) holds the spectrometer.
            RuntimeError: While connecting or disconnecting, or after
                :meth:`shutdown`.

        """
        self._check_alive()
        state = self.state
        if state is self.State.DISCONNECTED and not self._connect_queued:
            return
        if state not in {self.State.CONNECTED, self.State.FAULTED}:
            msg = f"disconnect_camera() en estado {state.value}"
            raise RuntimeError(msg)
        if self.settings_locked:
            msg = f"El espectrómetro está en uso por {self.owner}"
            raise SpectrometerBusyError(msg)
        self._disconnectRequested.emit()

    def request_settings(self, settings: SensorSettings) -> None:
        """Ask for new settings without blocking; the last request wins.

        Connected, the I/O thread applies it between two reads (A3) and
        ``settingsChanged`` reports what was applied. Disconnected, it is
        stored for the next connection and ``settingsChanged`` is emitted at
        once. Failures arrive by ``errorOccurred``, followed by
        ``settingsChanged`` with the settings in force.

        Args:
            settings: Validated settings (a ``SensorSettings`` cannot be
                invalid).

        Raises:
            TypeError: If ``settings`` is not a ``SensorSettings``.
            SettingsLockedError: If a reservation with ``lock_settings`` is
                active.
            RuntimeError: After :meth:`shutdown`.

        """
        _check_settings(settings)
        self._check_alive()
        if self.settings_locked:
            msg = f"Los parámetros están bloqueados por la reserva de {self.owner}"
            raise SettingsLockedError(msg)
        if self.state is self.State.DISCONNECTED:
            self._store_desired(settings)
            if not self._connect_queued:
                with self._pending_lock:
                    self._pending_settings = None
                return
            # A queued connection may have read the desired settings already:
            # the request is applied after it too (a no-op if they match).
        with self._pending_lock:
            self._pending_settings = settings
        self._applyRequested.emit()

    # -- operations of the worker threads ----------------------------------------

    def reserve(
        self,
        owner: str,
        *,
        preemptible: bool = False,
        lock_settings: bool = False,
        timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S,
    ) -> SpectrometerReservation:
        """Grant the exclusive reservation, preempting if needed.

        Blocks up to ``timeout_s``, so it must be called from a worker thread.
        See :meth:`SpectrometerController.reserve`.

        Args:
            owner: Name of the owner (``"live_view"``, ``"acquisition"``).
            preemptible: Whether a later non-preemptible request may take it.
            lock_settings: Block the panel requests while it is held.
            timeout_s: How long to wait for the current owner to release.

        Returns:
            The granted reservation.

        Raises:
            RuntimeError: If called from the interface thread.
            NotConnectedError: If not connected.
            CommunicationError: In ``FAULTED``.
            SpectrometerBusyError: If the owner is not preemptible or another
                request is pending.
            ReservationTimeoutError: If the owner did not release in time.

        """
        if QThread.currentThread() == self.thread():
            msg = (
                "reserve() bloquea: hay que llamarlo desde un hilo de trabajo, "
                "no desde el hilo de la interfaz"
            )
            raise RuntimeError(msg)
        return self._controller.reserve(
            owner,
            preemptible=preemptible,
            lock_settings=lock_settings,
            timeout_s=timeout_s,
        )

    # -- shutdown ------------------------------------------------------------------

    def shutdown(self, timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S) -> None:
        """Preempt, wait for the reservations, disconnect and stop the I/O thread.

        If ``timeout_s`` expires with an active reservation, it is invalidated
        (its reads raise ``ReservationError``) and the device is closed anyway.
        No operation is accepted afterwards. Idempotent.

        Args:
            timeout_s: How long to wait for the active owner and for the I/O
                thread.

        """
        if self._shut_down:
            return
        self._shut_down = True
        with self._pending_lock:
            self._pending_settings = None
        # Unblocks the I/O thread too: a pending disconnect or panel request
        # fails at once, and a connection in progress closes when it finishes.
        self._controller.shutdown(timeout_s)
        self._thread.quit()
        if not self._thread.wait(max(1, round(timeout_s * 1000))):
            logger.warning("El hilo de E/S del espectrómetro no terminó a tiempo")
        self._controller.remove_listener(self._listener)

    # -- internals -----------------------------------------------------------------

    def _check_alive(self) -> None:
        if self._shut_down:
            msg = "La sesión del espectrómetro ya se cerró (shutdown)"
            raise RuntimeError(msg)

    def _store_desired(self, settings: SensorSettings) -> None:
        self._desired = settings
        self.settingsChanged.emit(settings)

    def _take_pending(self) -> SensorSettings | None:
        with self._pending_lock:
            settings, self._pending_settings = self._pending_settings, None
        return settings

    def _report(self, message: str) -> None:
        self._error_message = message
        self.errorOccurred.emit(message)

    def _discard_pending(self, owner: str | None) -> None:
        if self._take_pending() is None:
            return
        message = DISCARDED_REQUEST_MESSAGE.format(owner=owner)
        logger.warning(message)
        self._report(message)
        self.settingsChanged.emit(self.settings)


class _ControllerListener:
    """Turns the callbacks of the controller into signals of the session.

    It keeps only a weak reference: a cycle would leave the session to the
    cyclic garbage collector, which may run in any thread, and a ``QObject``
    must be deleted in the interface thread.
    """

    def __init__(self, session: SpectrometerSession) -> None:
        self._session = weakref.ref(session)

    def on_state(self, state: SpectrometerController.State) -> None:
        if (session := self._session()) is not None:
            session.stateChanged.emit(state)

    def on_info(self, info: SpectrometerInfo | None) -> None:
        if (session := self._session()) is not None:
            session.infoChanged.emit(info)

    def on_settings(self, settings: SensorSettings) -> None:
        if (session := self._session()) is not None:
            session._desired = settings
            session.settingsChanged.emit(settings)

    def on_owner(self, owner: str | None) -> None:
        if (session := self._session()) is not None:
            session.ownerChanged.emit(owner)

    def on_preemption_requested(self, owner: str) -> None:
        if (session := self._session()) is not None:
            session.preemptionRequested.emit(owner)

    def on_settings_locked(self, locked: bool) -> None:
        if (session := self._session()) is None:
            return
        if locked:
            session._discard_pending(session.owner)
        session.settingsLockedChanged.emit(locked)

    def on_warning(self, message: str) -> None:
        if (session := self._session()) is not None:
            session._report(message)


class _IoWorker(QObject):
    """Runs the panel operations in the I/O thread, one at a time.

    Like the listener, it keeps only a weak reference to the session.
    """

    def __init__(self, session: SpectrometerSession) -> None:
        super().__init__()
        self._session = weakref.ref(session)
        self._controller = session.controller

    def _live_session(self) -> SpectrometerSession | None:
        session = self._session()
        if session is None or session._shut_down:
            return None
        return session

    @Slot()
    def refresh_cameras(self) -> None:
        if (session := self._live_session()) is None:
            return
        try:
            cameras = self._controller.list_cameras()
        except Exception as error:
            logger.exception("No se pudo listar las cámaras")
            session._report(f"No se pudo listar las cámaras: {error}")
            return
        session._cameras = list(cameras)
        session.camerasChanged.emit(list(cameras))

    @Slot(str)
    def connect_camera(self, camera_id: str) -> None:
        if (session := self._live_session()) is None:
            return
        error_message: str | None = None
        try:
            self._controller.connect(camera_id, session._desired, session._calibration)
        except CommunicationError as error:
            logger.exception("No se pudo conectar a %s", camera_id)
            error_message = (
                f"No se pudo conectar a {camera_id}: {error}. {BOOT_REMINDER}"
            )
        except Exception as error:
            if session._shut_down:
                logger.info("Conexión a %s interrumpida por el cierre", camera_id)
                return
            logger.exception("No se pudo conectar a %s", camera_id)
            error_message = f"No se pudo conectar a {camera_id}: {error}"
        finally:
            session._connect_queued = False
        if error_message is not None:
            session._report(error_message)

    @Slot()
    def disconnect_camera(self) -> None:
        if (session := self._live_session()) is None:
            return
        try:
            self._controller.disconnect()
        except Exception as error:
            if session._shut_down:
                logger.info("Desconexión reemplazada por el cierre: %s", error)
                return
            logger.exception("No se pudo desconectar")
            session._report(f"No se pudo desconectar: {error}")

    @Slot()
    def apply_pending(self) -> None:
        if (session := self._live_session()) is None:
            return
        settings = session._take_pending()
        if settings is None:
            return
        if self._controller.state is SpectrometerController.State.DISCONNECTED:
            session._store_desired(settings)
            return
        if not self._apply(session, settings):
            # Failed: the fields go back to the settings in force.
            session.settingsChanged.emit(session.settings)

    def _apply(self, session: SpectrometerSession, settings: SensorSettings) -> bool:
        """Apply a panel request; report failures. Returns whether it is settled."""
        controller = self._controller
        try:
            controller.apply_requested(settings)
        except SettingsLockedError as error:
            message = f"Se descartó el cambio de parámetros: {error}"
            logger.warning(message)
            session._report(message)
        except NotConnectedError as error:
            if session._shut_down:
                return True
            if controller.state is SpectrometerController.State.DISCONNECTED:
                # Disconnected meanwhile: keep it for the next connection.
                session._store_desired(settings)
                return True
            logger.warning("No se aplicaron los parámetros: %s", error)
            session._report(f"No se aplicaron los parámetros: {error}")
        except Exception as error:
            logger.exception("No se aplicaron los parámetros %s", settings)
            session._report(f"No se aplicaron los parámetros: {error}")
        else:
            return True
        return False


def _check_settings(settings: object) -> None:
    if not isinstance(settings, SensorSettings):
        msg = f"settings must be SensorSettings, got {type(settings).__name__}"
        raise TypeError(msg)

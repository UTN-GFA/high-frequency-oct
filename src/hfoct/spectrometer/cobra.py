r"""Driver of the Wasatch Cobra 2048 on a NI PCIe-1433 through pylablib (IMAQ).

pylablib is imported only here, and only when it is used, so the simulator
runs on a PC without NI-IMAQ. Everything goes through a :class:`GrabberPort`,
so the command sequence is tested with a fake grabber.

Serial protocol (Manual Cobra §2.2–2.3): 9600 baud 8N1, text commands ended
with ``\r`` that answer ``<ok>`` (or ``<err>``). ``serial_readline`` stops at
the terminator set in the camera file (``IMAQ.py:387``), which must be ``\n``.
"""

import contextlib
import logging
from collections.abc import Callable, Iterator

import numpy as np

from hfoct.spectrometer.driver import GrabberPort, configuration_commands
from hfoct.spectrometer.errors import (
    CommandRejectedError,
    CommunicationError,
    SpectrometerError,
)
from hfoct.spectrometer.settings import US_PER_S, SensorSettings
from hfoct.spectrometer.timing import SYSTEM_CLOCK, Clock
from hfoct.spectrometer.types import COUNTS_DTYPE, DeviceIdentity, RawBlock

logger = logging.getLogger(__name__)

# A3: each command waits for one line for at most 2 s.
COMMAND_TIMEOUT_S = 2.0
RESPONSE_OK = "<ok>"
RESPONSE_ERR = "<err>"
# pylablib warns below 500 ms because acquisition restarts may fail
# (IMAQ.py:108).
MIN_FRAMEWAIT_MS = 500
UNIDENTIFIED_MODEL = "Cobra (sin identificar)"
# Manual Cobra, Table 6: the camera takes about 30 s to boot.
BOOT_HINT = "Si se acaba de encender, el Cobra tarda unos 30 s en arrancar"
_CHUNK_NDIM = 3

GrabberFactory = Callable[[str], GrabberPort]
CameraLister = Callable[[], list[str]]


def _pylablib_open(camera_id: str) -> GrabberPort:
    from pylablib.devices import IMAQ  # noqa: PLC0415

    return IMAQ.IMAQCamera(camera_id)


def _pylablib_list() -> list[str]:
    from pylablib.devices import IMAQ  # noqa: PLC0415

    return list(IMAQ.list_cameras())


@contextlib.contextmanager
def _grabber_errors(action: str) -> Iterator[None]:
    try:
        yield
    except SpectrometerError:
        raise
    except Exception as error:
        msg = f"Error del grabber al {action}: {error}"
        raise CommunicationError(msg) from error


def _decode(raw: bytes | str) -> str:
    text = raw.decode("ascii", errors="replace") if isinstance(raw, bytes) else raw
    return text.strip().strip("\x00").strip()


class CobraDriver:
    """``SpectrometerDriver`` of the Cobra 2048 over pylablib's ``IMAQCamera``.

    Example:
        ``SpectrometerController(CobraDriver())`` for the real device, or
        ``CobraDriver(open_grabber=lambda camera_id: FakeGrabber())`` in tests.

    """

    def __init__(
        self,
        *,
        open_grabber: GrabberFactory | None = None,
        list_grabbers: CameraLister | None = None,
        command_timeout_s: float = COMMAND_TIMEOUT_S,
    ) -> None:
        """Create a closed driver.

        Args:
            open_grabber: Opens a ``GrabberPort`` for a camera id; by default
                ``pylablib.devices.IMAQ.IMAQCamera``.
            list_grabbers: Lists the camera ids; by default
                ``pylablib.devices.IMAQ.list_cameras``.
            command_timeout_s: Longest wait for each serial answer.

        """
        self._open_grabber = open_grabber or _pylablib_open
        self._list_grabbers = list_grabbers or _pylablib_list
        self._command_timeout_s = command_timeout_s
        self._grabber: GrabberPort | None = None
        self._identity: DeviceIdentity | None = None
        self._settings: SensorSettings | None = None
        self._framewait_ms: float | None = None
        self._last_polled = 0

    @property
    def clock(self) -> Clock:
        """The host clock (``time.perf_counter``)."""
        return SYSTEM_CLOCK

    @property
    def grabber(self) -> GrabberPort | None:
        """The open grabber, for diagnostics (hardware tests); ``None`` if closed."""
        return self._grabber

    def _require_grabber(self) -> GrabberPort:
        if self._grabber is None:
            msg = "La cámara no está abierta"
            raise CommunicationError(msg)
        return self._grabber

    # -- serial ---------------------------------------------------------------

    def _exchange(self, text: str) -> str:
        grabber = self._require_grabber()
        with _grabber_errors(f"enviar «{text}»"):
            grabber.serial_flush()
            grabber.serial_write(f"{text}\r")
            try:
                raw = grabber.serial_readline(timeout=self._command_timeout_s)
            except grabber.TimeoutError as error:
                msg = (
                    f"El espectrómetro no respondió a «{text}» en "
                    f"{self._command_timeout_s:g} s"
                )
                raise CommunicationError(msg) from error
        return _decode(raw)

    def _command(self, name: str, value: int | None = None) -> None:
        text = name if value is None else f"{name} {value}"
        response = self._exchange(text)
        logger.debug("Cobra: %s -> %r", text, response)
        if RESPONSE_ERR in response:
            msg = f"El espectrómetro rechazó «{text}» (respondió {response!r})"
            raise CommandRejectedError(msg, command=text)
        if RESPONSE_OK not in response:
            msg = f"Respuesta inesperada a «{text}»: {response!r}"
            raise CommunicationError(msg)

    def _identify(self) -> str:
        try:
            response = self._exchange("")
        except CommunicationError:
            logger.warning("El espectrómetro no respondió a la identificación (\\r)")
            return UNIDENTIFIED_MODEL
        model = response.replace(RESPONSE_OK, "").strip()
        if not model or RESPONSE_ERR in model:
            logger.warning("Identificación inesperada: %r", response)
            return UNIDENTIFIED_MODEL
        return model

    # -- SpectrometerDriver -------------------------------------------------------

    def list_cameras(self) -> list[str]:
        """List the IMAQ interfaces.

        Returns:
            Interface names such as ``"img0"``.

        Raises:
            CommunicationError: If NI-IMAQ is not available.

        """
        with _grabber_errors("listar las cámaras"):
            return list(self._list_grabbers())

    def open(self, camera_id: str) -> DeviceIdentity:
        """Open, identify, ``init``, ``lsc 0``, ``ats 0`` and read the geometry (A4).

        Args:
            camera_id: IMAQ interface name.

        Returns:
            What the grabber reports about the device.

        Raises:
            CommunicationError: If the grabber cannot be opened or the serial
                port fails.
            CommandRejectedError: If the camera answers ``<err>``.

        """
        self.close()
        try:
            grabber = self._open_grabber(camera_id)
        except Exception as error:
            msg = f"No se pudo abrir la cámara {camera_id!r}: {error}. {BOOT_HINT}"
            raise CommunicationError(msg) from error
        self._grabber = grabber
        try:
            model = self._identify()
            # Manual Cobra §1.4: init must precede any other command.
            self._command("init")
            self._command("lsc", 0)
            self._command("ats", 0)
            identity = self._read_identity(grabber, camera_id, model)
        except BaseException:
            self.close()
            raise
        self._identity = identity
        return identity

    def _read_identity(
        self, grabber: GrabberPort, camera_id: str, model: str
    ) -> DeviceIdentity:
        with _grabber_errors("leer los atributos"):
            # Default "rct" indexing: (rows, columns) = (L, P). The data of the
            # previous code confirm it: chunks of shape (n, 100, 2048).
            lines_per_frame, n_pixels = (int(v) for v in grabber.get_data_dimensions())
            bits = int(grabber.get_grabber_attribute_value("BITSPERPIXEL"))
            bytes_per_pixel = int(grabber.get_grabber_attribute_value("BYTESPERPIXEL"))
            framewait_ms = float(
                grabber.get_grabber_attribute_value("FRAMEWAIT_MSEC", 1000)
            )
            device_info = grabber.get_device_info()
        serial, interface = str(device_info[0]), str(device_info[1])
        self._framewait_ms = framewait_ms
        logger.info(
            "Grabber %s (interfaz %s, serie %s): %s, L = %d, P = %d, %d bit/px, "
            "%d B/px, FRAMEWAIT_MSEC = %g",
            camera_id,
            interface,
            serial,
            model,
            lines_per_frame,
            n_pixels,
            bits,
            bytes_per_pixel,
            framewait_ms,
        )
        if framewait_ms < MIN_FRAMEWAIT_MS:
            logger.warning(
                "FRAMEWAIT_MSEC = %g ms es menor que %d ms: puede fallar el reinicio "
                "de la adquisición (subirlo en NI MAX)",
                framewait_ms,
                MIN_FRAMEWAIT_MS,
            )
        return DeviceIdentity(
            camera_id=camera_id,
            model=model,
            n_pixels=n_pixels,
            lines_per_frame=lines_per_frame,
            bits_per_pixel=bits,
            bytes_per_pixel=bytes_per_pixel,
            grabber_serial=serial,
        )

    def close(self) -> None:
        """Stop the acquisition, ``lsc 0`` and close. Idempotent; never raises."""
        grabber = self._grabber
        if grabber is None:
            return
        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("detener la adquisición", self.stop_acquisition),
            ("enviar lsc 0", lambda: self._command("lsc", 0)),
            ("cerrar el grabber", grabber.close),
        )
        for action, step in steps:
            try:
                step()
            except Exception:
                logger.warning("Error al %s durante el cierre", action, exc_info=True)
        self._grabber = None
        self._identity = None
        self._settings = None

    def configure(
        self, current: SensorSettings | None, target: SensorSettings
    ) -> SensorSettings:
        """Send the A3 sequence, validating every answer.

        Args:
            current: Settings the device has now, or ``None`` to send all.
            target: Settings to reach.

        Returns:
            ``target``.

        Raises:
            CommandRejectedError: At the first ``<err>``.
            CommunicationError: At the first missing or unexpected answer.

        """
        self._require_grabber()
        self._settings = None  # unknown until the sequence finishes
        for name, value in configuration_commands(current, target):
            self._command(name, value)
        self._settings = target
        return target

    def start_acquisition(self, buffer_frames: int) -> int:
        """Set up the ring (``"sequence"``), use ``"chunks"`` and start.

        Args:
            buffer_frames: Requested ring size in blocks.

        Returns:
            The real ring size: pylablib trims it silently to the driver
            maximum (``IMAQ.py:468``).

        Raises:
            CommunicationError: If the grabber fails.

        """
        grabber = self._require_grabber()
        with _grabber_errors("iniciar la adquisición"):
            grabber.setup_acquisition(mode="sequence", nframes=buffer_frames)
            grabber.set_frame_format("chunks")
            grabber.start_acquisition()
            actual = int(grabber.get_frames_status().buffer_size)
        self._last_polled = 0
        self._check_framewait()
        return actual

    def _check_framewait(self) -> None:
        settings, identity = self._settings, self._identity
        if settings is None or identity is None or self._framewait_ms is None:
            return
        block_ms = identity.lines_per_frame * settings.line_time_us * 1000 / US_PER_S
        if block_ms >= self._framewait_ms:
            logger.warning(
                "Un bloque dura %.0f ms y FRAMEWAIT_MSEC es %g ms: el grabber puede "
                "dar timeout (H6)",
                block_ms,
                self._framewait_ms,
            )

    def stop_acquisition(self) -> None:
        """Stop the acquisition and free the ring. Idempotent.

        Raises:
            CommunicationError: If the grabber fails.

        """
        grabber = self._grabber
        if grabber is None:
            return
        with _grabber_errors("detener la adquisición"):
            grabber.stop_acquisition()
            grabber.clear_acquisition()

    def _acquired(self, grabber: GrabberPort) -> int:
        return int(grabber.get_frames_status().acquired)

    def poll(self, timeout_s: float) -> int:
        """Return the blocks acquired; wait up to ``timeout_s`` if none is new.

        Args:
            timeout_s: Longest wait, in seconds.

        Returns:
            Complete blocks since the start (``m``).

        Raises:
            CommunicationError: If the grabber fails.

        """
        grabber = self._require_grabber()
        with _grabber_errors("esperar un bloque"):
            acquired = self._acquired(grabber)
            if acquired <= self._last_polled and timeout_s > 0:
                try:
                    grabber.wait_for_frame(since="now", nframes=1, timeout=timeout_s)
                except grabber.TimeoutError:
                    pass
                acquired = self._acquired(grabber)
        self._last_polled = max(self._last_polled, acquired)
        return acquired

    def read(self, first: int, stop: int) -> RawBlock:
        """Copy blocks ``[first, stop)`` with ``missing_frame="skip"``.

        Args:
            first: First block wanted.
            stop: One past the last block wanted.

        Returns:
            The blocks still in the ring, ``(k · L, P)`` ``uint16``.

        Raises:
            CommunicationError: If the grabber fails, is not acquiring, or
                returns unexpected data.

        """
        grabber = self._require_grabber()
        with _grabber_errors("leer el ring"):
            frames, rng = grabber.read_multiple_images(
                rng=(first, stop), missing_frame="skip", return_rng=True
            )
        if frames is None or rng is None:
            msg = "El grabber no está adquiriendo"
            raise CommunicationError(msg)
        n_pixels = self._identity.n_pixels if self._identity is not None else 0
        lines = _stack_chunks(frames, n_pixels)
        lines_per_frame = self._identity.lines_per_frame if self._identity else 1
        expected = (int(rng[1]) - int(rng[0])) * lines_per_frame
        if lines.shape[0] != expected:
            msg = (
                f"El grabber devolvió {lines.shape[0]} líneas para {rng} "
                f"(se esperaban {expected})"
            )
            raise CommunicationError(msg)
        return RawBlock(first_frame=int(rng[0]), lines=lines)

    def grabber_lost_frames(self) -> int:
        """Return ``IMG_ATTR_LOST_FRAMES``, or 0 if it is not available.

        Returns:
            Cumulative lost-frame count of the grabber.

        """
        grabber = self._grabber
        if grabber is None:
            return 0
        try:
            return int(grabber.get_grabber_attribute_value("LOST_FRAMES", 0))
        except Exception:
            logger.debug("No se pudo leer LOST_FRAMES", exc_info=True)
            return 0


def _stack_chunks(frames: list[np.ndarray], n_pixels: int) -> np.ndarray:
    if not frames:
        return np.empty((0, n_pixels), dtype=COUNTS_DTYPE)
    chunks = [np.asarray(c) for c in frames]
    chunks = [c if c.ndim == _CHUNK_NDIM else c[np.newaxis] for c in chunks]
    data = chunks[0] if len(chunks) == 1 else np.concatenate(chunks, axis=0)
    lines = np.ascontiguousarray(data.reshape(-1, data.shape[-1]))
    if lines.dtype != COUNTS_DTYPE:
        msg = (
            f"El grabber entregó {lines.dtype}; se esperaba uint16 (BYTESPERPIXEL = 2)"
        )
        raise CommunicationError(msg)
    return lines

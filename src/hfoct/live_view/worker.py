"""Worker of the live view: reserve, read the newest block, process and emit.

``_LiveViewWorker`` lives in its own ``QThread``. The cycle runs in ticks of a
single-shot ``QTimer``, and every read waits at most 0.1 s, so between reads
the worker returns to its event loop and receives the stop, the credits, the
new ``Processor`` and the preemption. Only this worker touches the reservation
and the stream.
"""

import enum
import logging
import threading
import time
import weakref

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot

from hfoct.live_view.frames import FrameTiming, make_live_frame
from hfoct.live_view.pacing import BackgroundCapture, Pacer
from hfoct.processing import ProcessingInputError, Processor
from hfoct.spectrometer import (
    Frame,
    FrameStream,
    NotConnectedError,
    PreemptedError,
    ReadCancelledError,
    ReadTimeoutError,
    ReservationTimeoutError,
    SpectrometerBusyError,
    SpectrometerError,
    SpectrometerReservation,
    SpectrometerSession,
    StreamProfile,
)

logger = logging.getLogger(__name__)

OWNER = "live_view"
"""Owner name of the live view reservation."""
MAX_IN_FLIGHT = 2
"""Frames emitted and not yet drawn, at most (A2)."""
READ_SLICE_S = 0.1
"""Longest wait of one ``read_latest()``: the worker never blocks longer."""
RESERVE_TIMEOUT_S = 1.0
"""Longest wait of ``reserve()``; it only waits for a settings request."""
MAX_INPUT_ERRORS = 10
"""Consecutive ``ProcessingInputError`` that stop the view."""
MIN_STALL_S = 1.0
STALL_BLOCKS = 3
STALL_MESSAGE = (
    "El espectrómetro dejó de enviar datos. Revisa la conexión y vuelve a iniciar."
)
INPUT_ERRORS_MESSAGE = (
    "No se pudieron procesar {n} frames seguidos: {error}. La vista se detuvo."
)


class PauseReason(enum.Enum):
    """Why the live view wants to run and cannot."""

    PREEMPTED = "preempted"
    """A measurement or a disconnection took the spectrometer."""
    DEVICE_BUSY = "device_busy"
    """Another non-preemptible owner holds the spectrometer."""
    DISCONNECTED = "disconnected"
    """No spectrometer connected."""
    NO_PROCESSOR = "no_processor"
    """Processing has no ``Processor`` for the current axis."""


class _PreemptionListener:
    """Controller listener that wakes the worker on a preemption request.

    It runs in the thread that asks for the spectrometer, so the request
    reaches the worker without passing through the interface thread. It
    keeps only a weak reference to the worker: a cycle would leave the
    ``QObject`` to the cyclic collector, which may run in any thread.
    """

    def __init__(self, worker: "_LiveViewWorker") -> None:
        self._worker = weakref.ref(worker)

    def on_preemption_requested(self, owner: str) -> None:
        if owner != OWNER:
            return
        worker = self._worker()
        if worker is None:
            return
        worker._preempt_flag.set()
        try:
            worker._preemptRequested.emit(owner)
        except RuntimeError:  # the C++ object is gone: nothing to wake
            logger.debug("Preempción para un worker ya destruido")


class _LiveViewWorker(QObject):
    """Cycle of the live view in its own thread (see the module docstring).

    Every input is a slot reached by a queued connection. Every output
    carries the run number given by ``start()``, so the session ignores what
    a previous run emits late.
    """

    running = Signal(int)
    paused = Signal(object, int)
    failed = Signal(str, int)
    stopped = Signal(int)
    frameReady = Signal(object, int)
    captureProgress = Signal(int, int, bool)
    captureFinished = Signal(object)
    captureFailed = Signal(str)
    _preemptRequested = Signal(str)

    def __init__(self, spectrometer: SpectrometerSession) -> None:
        """Create the worker in the interface thread; move it to its thread after.

        Args:
            spectrometer: Session to reserve from.

        """
        super().__init__()
        self._spectrometer = spectrometer
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._cancel = threading.Event()
        self._preempt_flag = threading.Event()
        self._preemptRequested.connect(self.on_preemption_requested)
        self.listener = _PreemptionListener(self)

        self._run = 0
        self._processor: Processor | None = None
        self._pacer = Pacer(1.0)
        self._reservation: SpectrometerReservation | None = None
        self._stream: FrameStream | None = None
        self._credits = MAX_IN_FLIGHT
        self._waiting_credit = False
        self._cycle: tuple[float, float] | None = None
        self._last_block_s = 0.0
        self._skipped_base = 0
        self._input_errors = 0
        self._capture: BackgroundCapture | None = None

    # -- inputs (slots) --------------------------------------------------------------

    @Slot(object, float, int)
    def start(self, processor: Processor | None, rate_hz: float, run: int) -> None:
        """Reserve, open the stream and schedule the first tick.

        Args:
            processor: ``Processor`` in force.
            rate_hz: Target rate.
            run: Run number, echoed in every output.

        """
        self._teardown()
        self._run = run
        self._processor = processor
        self._pacer = Pacer(1.0 / rate_hz)
        self._credits = MAX_IN_FLIGHT
        self._input_errors = 0
        self._cancel.clear()
        self._preempt_flag.clear()
        if processor is None:
            self.paused.emit(PauseReason.NO_PROCESSOR, run)
            return
        try:
            reservation = self._spectrometer.reserve(
                OWNER, preemptible=True, timeout_s=RESERVE_TIMEOUT_S
            )
        except NotConnectedError:
            self.paused.emit(PauseReason.DISCONNECTED, run)
            return
        except (SpectrometerBusyError, ReservationTimeoutError) as error:
            logger.info("La vista en vivo espera el espectrómetro: %s", error)
            self.paused.emit(PauseReason.DEVICE_BUSY, run)
            return
        except Exception as error:
            logger.exception("La vista en vivo no pudo reservar el espectrómetro")
            self.failed.emit(f"No se pudo iniciar la vista en vivo: {error}", run)
            return
        self._reservation = reservation
        try:
            stream = reservation.open_stream(StreamProfile.LIVE)
        except PreemptedError:
            self._pause(PauseReason.PREEMPTED)
            return
        except Exception as error:
            logger.exception("La vista en vivo no pudo abrir el stream")
            self._fail(f"No se pudo iniciar la vista en vivo: {error}")
            return
        self._stream = stream
        self._skipped_base = stream.status().skipped_lines_total
        self._last_block_s = time.perf_counter()
        logger.info("Vista en vivo en marcha a %g Hz", rate_hz)
        self.running.emit(run)
        self._schedule(0.0)

    @Slot()
    def stop(self) -> None:
        """Cancel the capture, release and emit ``stopped``."""
        self._cancel_capture()
        self._teardown()
        self.stopped.emit(self._run)

    @Slot()
    def shutdown(self) -> None:
        """Release and quit the thread; the last input the worker handles."""
        self._cancel_capture()
        self._teardown()
        self.stopped.emit(self._run)
        QThread.currentThread().quit()

    @Slot(str)
    def on_preemption_requested(self, owner: str) -> None:
        """Release at once if the live view is the owner asked to release.

        Args:
            owner: Owner that must release.

        """
        if owner != OWNER or self._reservation is None:
            return
        self._pause(PauseReason.PREEMPTED)

    @Slot(object)
    def set_processor(self, processor: Processor | None) -> None:
        """Use a new ``Processor`` from the next frame; ``None`` pauses.

        Args:
            processor: New ``Processor``, or ``None`` in ``NO_AXIS``.

        """
        self._processor = processor
        if processor is None and self._reservation is not None:
            self._pause(PauseReason.NO_PROCESSOR)

    @Slot(float)
    def set_rate(self, rate_hz: float) -> None:
        """Change the period of the ``Pacer`` from the next cycle.

        Args:
            rate_hz: New target rate.

        """
        self._pacer.period_s = 1.0 / rate_hz
        if self._stream is not None and self._timer.isActive():
            self._schedule(self._pacer.wait_s())

    @Slot(int)
    def grant_credit(self, run: int) -> None:
        """Take back a credit; resume the cycle if it was waiting for one.

        Args:
            run: Run the credit belongs to; others are ignored.

        """
        if run != self._run:
            return
        self._credits = min(MAX_IN_FLIGHT, self._credits + 1)
        if self._waiting_credit and self._stream is not None:
            self._waiting_credit = False
            self._schedule(self._pacer.wait_s())

    @Slot(int)
    def start_capture(self, n_blocks: int) -> None:
        """Keep the lines of the next ``n_blocks`` frames (A5).

        Args:
            n_blocks: Frames to average.

        """
        self._capture = BackgroundCapture(n_blocks)
        self.captureProgress.emit(0, n_blocks, False)  # noqa: FBT003

    @Slot()
    def cancel_capture(self) -> None:
        """Cancel the capture in progress, if any."""
        self._cancel_capture()

    # -- cycle ---------------------------------------------------------------------

    def _schedule(self, delay_s: float) -> None:
        self._timer.start(max(0, round(delay_s * 1000)))

    def _preempted(self) -> bool:
        reservation = self._reservation
        return self._preempt_flag.is_set() or (
            reservation is not None and reservation.preemption_requested
        )

    @Slot()
    def _tick(self) -> None:
        stream = self._stream
        if stream is None:
            return
        if self._preempted():
            self._pause(PauseReason.PREEMPTED)
            return
        if self._credits <= 0:
            self._waiting_credit = True
            return
        if self._cycle is None:
            wait_s = self._pacer.wait_s()
            if wait_s > 0:
                self._schedule(wait_s)
                return
            self._cycle = (self._pacer.begin(), time.perf_counter())
        frame = self._read(stream)
        if frame is not None:
            self._handle(stream, frame)

    def _handle(self, stream: FrameStream, frame: Frame) -> None:
        """Process a frame read in this cycle and emit it."""
        read_end_s = time.perf_counter()
        self._last_block_s = read_end_s
        due_s, read_start_s = self._cycle or (read_end_s, read_end_s)
        self._cycle = None
        processor = self._processor
        if self._preempted() or processor is None:
            self._pause(
                PauseReason.PREEMPTED
                if processor is not None
                else PauseReason.NO_PROCESSOR
            )
            return
        try:
            processed = processor.process(frame)
        except ProcessingInputError as error:
            self._input_errors += 1
            logger.warning("Frame descartado: %s", error)
            if self._input_errors >= MAX_INPUT_ERRORS:
                self._fail(
                    INPUT_ERRORS_MESSAGE.format(n=self._input_errors, error=error)
                )
            else:
                self._schedule(self._pacer.wait_s())
            return
        self._input_errors = 0
        timing = FrameTiming(due_s, read_start_s, read_end_s, time.perf_counter())
        skipped_total = stream.status().skipped_lines_total
        live = make_live_frame(
            processed,
            processor.axis.wavelength_nm,
            skipped_lines=skipped_total - self._skipped_base,
            timing=timing,
        )
        self._skipped_base = skipped_total
        self._capture_frame(frame, processor)
        self._credits -= 1
        self.frameReady.emit(live, self._run)
        self._schedule(self._pacer.wait_s())

    def _read(self, stream: FrameStream) -> Frame | None:
        """Read one slice; ``None`` if the tick ended (retry, pause or failure)."""
        try:
            return stream.read_latest(timeout_s=READ_SLICE_S, cancel=self._cancel)
        except ReadTimeoutError:
            block_s = stream.settings.block_period_s(stream.lines_per_frame)
            stall_s = max(MIN_STALL_S, STALL_BLOCKS * block_s)
            if time.perf_counter() - self._last_block_s > stall_s:
                logger.error("Sin bloques durante %.1f s", stall_s)
                self._fail(STALL_MESSAGE)
            else:
                self._schedule(0.0)
        except PreemptedError, ReadCancelledError:
            self._pause(PauseReason.PREEMPTED)
        except SpectrometerError as error:
            logger.exception("Error al leer en la vista en vivo")
            self._fail(str(error))
        except Exception as error:
            logger.exception("Error inesperado al leer en la vista en vivo")
            self._fail(f"Error al leer el espectrómetro: {error}")
        return None

    def _capture_frame(self, frame: Frame, processor: Processor) -> None:
        capture = self._capture
        if capture is None:
            return
        progress = capture.add(frame)
        if progress.restarted:
            logger.info(
                "Cambiaron los parámetros: la captura del fondo empieza de nuevo"
            )
        self.captureProgress.emit(progress.done, progress.total, progress.restarted)
        if not capture.done:
            return
        self._capture = None
        reservation = self._reservation
        info = reservation.info if reservation is not None else None
        camera_id = info.camera_id if info is not None else ""
        try:
            reference = capture.build(camera_id=camera_id, n_pixels=processor.n_pixels)
        except Exception as error:
            logger.exception("No se pudo armar el fondo")
            self.captureFailed.emit(f"No se pudo capturar el fondo: {error}")
            return
        logger.info("Fondo capturado: %d líneas", reference.n_lines)
        self.captureFinished.emit(reference)

    # -- exits ---------------------------------------------------------------------

    def _cancel_capture(self) -> None:
        if self._capture is not None:
            self._capture = None
            self.captureFailed.emit("")

    def _pause(self, reason: PauseReason) -> None:
        self._cancel_capture()
        self._teardown()
        logger.info("Vista en vivo en pausa: %s", reason.value)
        self.paused.emit(reason, self._run)

    def _fail(self, message: str) -> None:
        self._cancel_capture()
        self._teardown()
        self.failed.emit(message, self._run)

    def _teardown(self) -> None:
        """Close the stream and release; runs on every exit, errors included."""
        self._timer.stop()
        self._cycle = None
        self._waiting_credit = False
        stream, self._stream = self._stream, None
        reservation, self._reservation = self._reservation, None
        if stream is not None:
            try:
                stream.close()
            except Exception:
                logger.exception("Error al cerrar el stream de la vista en vivo")
        if reservation is not None:
            try:
                reservation.release()
            except Exception:
                logger.exception("Error al liberar la reserva de la vista en vivo")

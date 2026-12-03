"""ViewModel of the live view: state, worker, stats and notices.

:class:`LiveViewSession` lives in the interface thread. It owns the
:class:`_LiveViewWorker` and its ``QThread``, follows the spectrometer and
processing sessions to pause and resume, discards stale frames, returns the
credits to the worker and summarizes the performance in ``LiveStats``.
"""

import enum
import logging
import time
from dataclasses import replace

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from hfoct.live_view.config import (
    LiveViewConfig,
    check_capture_blocks,
    check_refresh_rate,
)
from hfoct.live_view.editor import ProcessingEditor
from hfoct.live_view.errors import LiveViewError
from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.monitor import LiveMonitor, LiveStats, Notice, build_notices
from hfoct.live_view.pacing import CaptureProgress
from hfoct.live_view.plot_options import PlotOptions
from hfoct.live_view.worker import PauseReason, _LiveViewWorker
from hfoct.processing import (
    BackgroundReference,
    ProcessingConfigError,
    ProcessingInputError,
    ProcessingSession,
    Processor,
)
from hfoct.spectrometer import SpectrometerSession

logger = logging.getLogger(__name__)

STATS_INTERVAL_MS = 500
"""Period of the ``LiveStats`` snapshots while ``RUNNING``."""
RETRY_DELAY_MS = 100
"""Delay before trying again when a pause ends before it is reported."""
MAX_RETRIES = 20
"""Consecutive automatic retries; after them, only the signals resume."""

PAUSE_TEXT = {
    PauseReason.DISCONNECTED: "Esperando el espectrómetro",
    PauseReason.NO_PROCESSOR: (
        "Pausada: no se puede procesar con el eje del espectrómetro"
    ),
}
OWNER_PAUSE_TEXT = {
    "acquisition": "Pausada: medición en curso",
    "spectrometer": "Pausada: desconectando el espectrómetro",
}


class LiveViewSession(QObject):
    """State of the live view, with its worker thread.

    Signals:
        stateChanged(State): The state or the pause reason changed.
        configChanged(object): New ``LiveViewConfig``.
        frameReady(object): Frame accepted for drawing (``LiveFrame``). The
            View must call :meth:`acknowledge_frame` after drawing it.
        statsChanged(object): New ``LiveStats`` every 0.5 s, or ``None`` on
            leaving ``RUNNING``.
        noticesChanged(object): New tuple of ``Notice``.
        captureChanged(object): Progress of the background capture
            (``CaptureProgress``), or ``None`` when it ends.
        errorOccurred(str): Error for the user, in Spanish.

    """

    class State(enum.Enum):
        """State of the live view."""

        IDLE = "idle"
        """Stopped by the user or by an error. No reservation."""
        STARTING = "starting"
        """The worker reserves and opens the stream."""
        RUNNING = "running"
        """The cycle is running."""
        PAUSED = "paused"
        """Wants to run and cannot; see ``pause_reason``. No reservation."""
        STOPPING = "stopping"
        """The worker closes the stream and releases."""

    PauseReason = PauseReason

    stateChanged = Signal(object)
    configChanged = Signal(object)
    frameReady = Signal(object)
    statsChanged = Signal(object)
    noticesChanged = Signal(object)
    captureChanged = Signal(object)
    errorOccurred = Signal(str)

    # Requests to the worker (queued connections).
    _startRequested = Signal(object, float, int)
    _stopRequested = Signal()
    _shutdownRequested = Signal()
    _creditGranted = Signal(int)
    _rateChanged = Signal(float)
    _captureRequested = Signal(int)
    _captureCancelled = Signal()

    def __init__(
        self,
        spectrometer: SpectrometerSession,
        processing: ProcessingSession,
        config: LiveViewConfig | None = None,
        parent: QObject | None = None,
    ) -> None:
        """Create the worker and its thread, and follow both sessions.

        Args:
            spectrometer: Session to reserve and read from.
            processing: Session of the ``Processor`` in force.
            config: Configuration, for example from the preferences;
                ``None`` uses ``LiveViewConfig()``.
            parent: Qt parent.

        Raises:
            TypeError: If ``config`` is not a ``LiveViewConfig``.

        """
        super().__init__(parent)
        config = LiveViewConfig() if config is None else config
        _check_config(config)
        self._spectrometer = spectrometer
        self._processing = processing
        self._config = config
        self._state = self.State.IDLE
        self._pause_reason: PauseReason | None = None
        self._want_running = False
        self._run = 0
        self._retries = 0
        self._stats: LiveStats | None = None
        self._notices: tuple[Notice, ...] = ()
        self._capture: CaptureProgress | None = None
        self._capture_activate = True
        self._last_frame: LiveFrame | None = None
        self._error_message = ""
        self._shut_down = False
        self._monitor = LiveMonitor(config.refresh_rate_hz)
        self._editor = ProcessingEditor(processing, parent=self)

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(STATS_INTERVAL_MS)
        self._stats_timer.timeout.connect(self._take_snapshot)
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.setInterval(RETRY_DELAY_MS)
        self._retry_timer.timeout.connect(self._retry)

        self._thread = QThread()
        self._thread.setObjectName("live-view")
        worker = _LiveViewWorker(spectrometer)
        worker.moveToThread(self._thread)
        self._worker = worker
        self._connect_worker(worker)
        self._follow_sessions()
        self._thread.start()
        self._update_notices()

    # -- properties ------------------------------------------------------------

    @property
    def state(self) -> "LiveViewSession.State":
        """State of the live view."""
        return self._state

    @property
    def pause_reason(self) -> PauseReason | None:
        """Reason of ``PAUSED``; ``None`` in other states."""
        return self._pause_reason

    @property
    def pause_text(self) -> str:
        """Why the view is paused, for the user; empty outside ``PAUSED``.

        For ``PREEMPTED`` and ``DEVICE_BUSY`` it depends on who holds the
        spectrometer: «Pausada: medición en curso» with ``"acquisition"`` and
        «Pausada: desconectando el espectrómetro» with ``"spectrometer"``.
        """
        reason = self._pause_reason
        if self._state is not self.State.PAUSED or reason is None:
            return ""
        if reason in PAUSE_TEXT:
            return PAUSE_TEXT[reason]
        owner = self._spectrometer.owner
        disconnecting = self._spectrometer.state in {
            SpectrometerSession.State.DISCONNECTING,
            SpectrometerSession.State.DISCONNECTED,
        }
        if disconnecting:
            return OWNER_PAUSE_TEXT["spectrometer"]
        if owner is None:
            return "Esperando el espectrómetro"
        return OWNER_PAUSE_TEXT.get(owner, f"Pausada: en uso por {owner}")

    @property
    def config(self) -> LiveViewConfig:
        """Rate, plots and options."""
        return self._config

    @property
    def stats(self) -> LiveStats | None:
        """Last snapshot; ``None`` outside ``RUNNING``."""
        return self._stats

    @property
    def notices(self) -> tuple[Notice, ...]:
        """Notices in force, warnings first."""
        return self._notices

    @property
    def capture(self) -> CaptureProgress | None:
        """Progress of the background capture, or ``None``."""
        return self._capture

    @property
    def last_frame(self) -> LiveFrame | None:
        """Last frame accepted for drawing."""
        return self._last_frame

    @property
    def editor(self) -> ProcessingEditor:
        """Editor of the processing configuration."""
        return self._editor

    @property
    def processing(self) -> ProcessingSession:
        """Processing session the view follows."""
        return self._processing

    @property
    def spectrometer(self) -> SpectrometerSession:
        """Spectrometer session the view reads from."""
        return self._spectrometer

    @property
    def error_message(self) -> str:
        """Last error sent with ``errorOccurred``."""
        return self._error_message

    # -- actions -------------------------------------------------------------------

    def start(self) -> None:
        """Start, or wait in ``PAUSED``; does nothing outside ``IDLE``.

        Raises:
            RuntimeError: After :meth:`shutdown`.

        """
        if self._shut_down:
            msg = "La vista en vivo ya se cerró (shutdown)"
            raise RuntimeError(msg)
        if self._state is not self.State.IDLE:
            return
        self._want_running = True
        self._retries = 0
        self._try_start()

    def stop(self) -> None:
        """Stop and release; cancels the capture. Does nothing in ``IDLE``."""
        self._want_running = False
        self._retry_timer.stop()
        self._clear_capture()
        if self._state in {self.State.STARTING, self.State.RUNNING}:
            self._set_state(self.State.STOPPING)
            self._stopRequested.emit()
        elif self._state is self.State.PAUSED:
            self._stopRequested.emit()
            self._set_state(self.State.IDLE)

    def set_refresh_rate(self, rate_hz: float) -> None:
        """Change the target rate from the next cycle.

        Args:
            rate_hz: From 0.1 to 60 Hz.

        Raises:
            LiveViewConfigError: If it is out of range.

        """
        rate = check_refresh_rate(rate_hz)
        self.set_config(replace(self._config, refresh_rate_hz=rate))

    def set_config(self, config: LiveViewConfig) -> None:
        """Replace the whole configuration (plots, rate, options).

        Args:
            config: New configuration, already validated.

        Raises:
            TypeError: If ``config`` is not a ``LiveViewConfig``.

        """
        _check_config(config)
        if config == self._config:
            return
        old = self._config
        self._config = config
        if config.refresh_rate_hz != old.refresh_rate_hz:
            self._monitor.target_hz = config.refresh_rate_hz
            self._rateChanged.emit(config.refresh_rate_hz)
        self.configChanged.emit(config)

    def set_plot_options(self, slot_id: str, options: PlotOptions) -> None:
        """Change the options of one plot.

        Args:
            slot_id: Identifier of the slot.
            options: Options of its kind.

        Raises:
            LiveViewConfigError: If the slot does not exist or the options
                are of another kind.

        """
        self.set_config(self._config.with_plot_options(slot_id, options))

    @Slot(object, float)
    def acknowledge_frame(self, frame: LiveFrame, drawn_s: float) -> None:
        """Return the credit of a drawn frame and record it in the stats.

        Args:
            frame: The frame received by ``frameReady``.
            drawn_s: ``time.perf_counter()`` after drawing it.

        """
        if self._state is self.State.RUNNING:
            self._monitor.record_drawn(frame, drawn_s)
        self._creditGranted.emit(self._run)

    def capture_background(
        self, n_blocks: int | None = None, *, activate: bool = True
    ) -> None:
        """Average the next ``n_blocks`` frames into a reference background (A5).

        The user covers the sample arm first. When it ends, the background is
        set with ``processing.set_background()`` and, with ``activate``, the
        ``"reference"`` mode is applied after it (that order avoids C9).

        Args:
            n_blocks: Blocks to average, 1 to 100; ``None`` uses
                ``config.capture_blocks``. Another value is remembered.
            activate: Switch to ``background_mode="reference"`` afterwards.

        Raises:
            LiveViewError: Outside ``RUNNING``.
            LiveViewConfigError: If ``n_blocks`` is out of range.

        """
        if self._state is not self.State.RUNNING:
            msg = "Para capturar el fondo la vista en vivo tiene que estar en marcha"
            raise LiveViewError(msg)
        n = self._config.capture_blocks if n_blocks is None else n_blocks
        n = check_capture_blocks(n)
        if n != self._config.capture_blocks:
            self.set_config(replace(self._config, capture_blocks=n))
        self._capture_activate = activate
        self._set_capture(CaptureProgress(0, n))
        self._captureRequested.emit(n)

    def cancel_capture(self) -> None:
        """Cancel the capture in progress; the background in force stays."""
        self._clear_capture()

    def clear_background(self) -> None:
        """Clear the reference background (``processing.set_background(None)``)."""
        self._processing.set_background(None)

    def shutdown(self, timeout_s: float = 2.0) -> None:
        """Stop following the sessions, release and stop the worker thread.

        Blocks up to ``timeout_s``. Afterwards the view never resumes.
        Idempotent.

        Args:
            timeout_s: How long to wait for the worker thread.

        """
        if self._shut_down:
            return
        self._shut_down = True
        self._want_running = False
        self._stats_timer.stop()
        self._retry_timer.stop()
        spectrometer, processing, worker = (
            self._spectrometer,
            self._processing,
            self._worker,
        )
        spectrometer.controller.remove_listener(worker.listener)
        for signal, slot in (
            (spectrometer.preemptionRequested, worker.on_preemption_requested),
            (spectrometer.ownerChanged, self._on_owner_changed),
            (spectrometer.stateChanged, self._on_spectrometer_state),
            (processing.processorChanged, worker.set_processor),
            (processing.processorChanged, self._on_processor_changed),
            (processing.backgroundChanged, self._on_processing_changed),
            (processing.configChanged, self._on_processing_changed),
        ):
            try:
                signal.disconnect(slot)
            except RuntimeError, TypeError:
                logger.debug("Señal ya desconectada: %s", signal)
        worker._cancel.set()  # aborts a read in progress
        self._shutdownRequested.emit()
        if not self._thread.wait(max(1, round(timeout_s * 1000))):
            logger.error("El hilo de la vista en vivo no terminó en %g s", timeout_s)
        self._capture = None
        self._pause_reason = None
        if self._state is not self.State.IDLE:
            self._state = self.State.IDLE
            self.stateChanged.emit(self._state)

    # -- construction ----------------------------------------------------------------

    def _connect_worker(self, worker: _LiveViewWorker) -> None:
        """Connect the requests to the worker and its outputs to the session."""
        self._startRequested.connect(worker.start)
        self._stopRequested.connect(worker.stop)
        self._shutdownRequested.connect(worker.shutdown)
        self._creditGranted.connect(worker.grant_credit)
        self._rateChanged.connect(worker.set_rate)
        self._captureRequested.connect(worker.start_capture)
        self._captureCancelled.connect(worker.cancel_capture)
        worker.running.connect(self._on_running)
        worker.paused.connect(self._on_paused)
        worker.failed.connect(self._on_failed)
        worker.stopped.connect(self._on_stopped)
        worker.frameReady.connect(self._on_frame)
        worker.captureProgress.connect(self._on_capture_progress)
        worker.captureFinished.connect(self._on_capture_finished)
        worker.captureFailed.connect(self._on_capture_failed)

    def _follow_sessions(self) -> None:
        """Connect to the spectrometer and processing sessions.

        The preemption reaches the worker without the interface thread: by
        the controller listener and by a queued connection.
        """
        spectrometer, processing, worker = (
            self._spectrometer,
            self._processing,
            self._worker,
        )
        spectrometer.controller.add_listener(worker.listener)
        spectrometer.preemptionRequested.connect(worker.on_preemption_requested)
        spectrometer.ownerChanged.connect(self._on_owner_changed)
        spectrometer.stateChanged.connect(self._on_spectrometer_state)
        processing.processorChanged.connect(worker.set_processor)
        processing.processorChanged.connect(self._on_processor_changed)
        processing.backgroundChanged.connect(self._on_processing_changed)
        processing.configChanged.connect(self._on_processing_changed)

    # -- state -----------------------------------------------------------------------

    def _set_state(
        self, state: "LiveViewSession.State", reason: PauseReason | None = None
    ) -> None:
        old = (self._state, self._pause_reason)
        self._state, self._pause_reason = state, reason
        if state is self.State.RUNNING:
            self._stats_timer.start()
        else:
            self._stats_timer.stop()
            if self._stats is not None:
                self._stats = None
                self.statsChanged.emit(None)
        if old != (state, reason):
            logger.info(
                "Vista en vivo: %s%s",
                state.value,
                f" ({reason.value})" if reason is not None else "",
            )
            self.stateChanged.emit(state)
            self._update_notices()

    def _blocker(self) -> PauseReason | None:
        """Check in the interface thread what would make ``reserve()`` fail."""
        if self._spectrometer.state is not SpectrometerSession.State.CONNECTED:
            return PauseReason.DISCONNECTED
        if self._processing.processor is None:
            return PauseReason.NO_PROCESSOR
        if self._spectrometer.owner is not None:
            return PauseReason.DEVICE_BUSY
        return None

    def _try_start(self) -> None:
        if self._shut_down or not self._want_running:
            return
        reason = self._blocker()
        if reason is not None:
            self._set_state(self.State.PAUSED, reason)
            return
        self._run += 1
        self._monitor.reset()
        self._set_state(self.State.STARTING)
        self._startRequested.emit(
            self._processing.processor, self._config.refresh_rate_hz, self._run
        )

    def _resume_if(self, *reasons: PauseReason) -> None:
        if self._state is self.State.PAUSED and self._pause_reason in reasons:
            self._retries = 0
            self._try_start()

    @Slot()
    def _retry(self) -> None:
        if self._state is self.State.PAUSED:
            self._try_start()

    # -- worker outputs ---------------------------------------------------------------

    def _current(self, run: int) -> bool:
        return run == self._run and not self._shut_down

    @Slot(int)
    def _on_running(self, run: int) -> None:
        if self._current(run) and self._state is self.State.STARTING:
            self._retries = 0
            self._set_state(self.State.RUNNING)

    @Slot(object, int)
    def _on_paused(self, reason: PauseReason, run: int) -> None:
        if not self._current(run) or self._state not in {
            self.State.STARTING,
            self.State.RUNNING,
        }:
            return
        self._clear_capture(notify_worker=False)
        self._set_state(self.State.PAUSED, reason)
        # The condition may have ended before this report arrived (for
        # example, the owner released already): try again shortly.
        if self._blocker() is None and self._retries < MAX_RETRIES:
            self._retries += 1
            self._retry_timer.start()

    @Slot(str, int)
    def _on_failed(self, message: str, run: int) -> None:
        if not self._current(run) or self._state not in {
            self.State.STARTING,
            self.State.RUNNING,
        }:
            return
        self._want_running = False
        self._clear_capture(notify_worker=False)
        self._set_state(self.State.IDLE)
        self._report(message)

    @Slot(int)
    def _on_stopped(self, run: int) -> None:
        if self._current(run) and self._state is self.State.STOPPING:
            self._set_state(self.State.IDLE)

    @Slot(object, int)
    def _on_frame(self, frame: LiveFrame, run: int) -> None:
        if not self._current(run) or self._state is not self.State.RUNNING:
            return  # that run is over: its credits do not matter
        if frame.resolved is not self._processing.resolved:
            self._monitor.record_stale(frame, time.perf_counter())
            self._creditGranted.emit(run)
            return
        self._last_frame = frame
        self.frameReady.emit(frame)

    @Slot(int, int, bool)
    def _on_capture_progress(self, done: int, total: int, restarted: bool) -> None:
        if self._capture is None:
            return
        if restarted:
            logger.info("La captura del fondo empezó de nuevo")
        self._set_capture(CaptureProgress(done, total, restarted))

    @Slot(object)
    def _on_capture_finished(self, reference: BackgroundReference) -> None:
        if self._capture is None:
            return
        processing = self._processing
        try:
            processing.set_background(reference)
        except ProcessingInputError as error:
            logger.exception("No se pudo usar el fondo capturado")
            self._set_capture(None)
            self._report(f"No se pudo usar el fondo capturado: {error}")
            return
        if self._capture_activate and processing.config.background_mode != "reference":
            try:
                processing.set_config(
                    replace(processing.config, background_mode="reference")
                )
            except ProcessingConfigError as error:
                logger.exception("No se pudo activar la resta del fondo")
                self._report(f"No se pudo activar la resta del fondo: {error}")
        self._set_capture(None)

    @Slot(str)
    def _on_capture_failed(self, message: str) -> None:
        if self._capture is None:
            return
        self._set_capture(None)
        if message:
            self._report(message)

    # -- other sessions ------------------------------------------------------------

    @Slot(object)
    def _on_owner_changed(self, owner: str | None) -> None:
        if self._state is not self.State.PAUSED:
            return
        if owner is None:
            self._resume_if(PauseReason.PREEMPTED, PauseReason.DEVICE_BUSY)
        else:
            self.stateChanged.emit(self._state)  # the pause text changed

    @Slot(object)
    def _on_spectrometer_state(self, state: object) -> None:
        if state is SpectrometerSession.State.CONNECTED:
            if self._state is self.State.IDLE and self._config.start_on_connect:
                self.start()
                return
            self._resume_if(PauseReason.DISCONNECTED)
        elif self._state is self.State.PAUSED:
            self.stateChanged.emit(self._state)  # the pause text changed

    @Slot(object)
    def _on_processor_changed(self, processor: Processor | None) -> None:
        if processor is not None:
            self._resume_if(PauseReason.NO_PROCESSOR)
        self._update_notices()

    @Slot(object)
    def _on_processing_changed(self, _value: object) -> None:
        self._update_notices()

    # -- stats, notices and capture ------------------------------------------------

    @Slot()
    def _take_snapshot(self) -> None:
        self._stats = self._monitor.snapshot(time.perf_counter())
        self.statsChanged.emit(self._stats)
        self._update_notices()

    def _update_notices(self) -> None:
        processing = self._processing
        stats = self._stats if self._state is self.State.RUNNING else None
        notices = build_notices(
            stats,
            resolved=processing.resolved,
            background=processing.background,
            background_mode=processing.config.background_mode,
        )
        if notices == self._notices:
            return
        for notice in set(notices) - set(self._notices):
            logger.info("Aviso: %s", notice.text)
        self._notices = notices
        self.noticesChanged.emit(notices)

    def _set_capture(self, capture: CaptureProgress | None) -> None:
        self._capture = capture
        self.captureChanged.emit(capture)

    def _clear_capture(self, *, notify_worker: bool = True) -> None:
        if self._capture is None:
            return
        if notify_worker:
            self._captureCancelled.emit()
        self._set_capture(None)

    def _report(self, message: str) -> None:
        self._error_message = message
        self.errorOccurred.emit(message)


def _check_config(config: object) -> None:
    if not isinstance(config, LiveViewConfig):
        msg = f"config must be LiveViewConfig, got {type(config).__name__}"
        raise TypeError(msg)

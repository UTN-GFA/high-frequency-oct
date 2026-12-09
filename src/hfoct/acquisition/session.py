"""ViewModel of the acquisition: draft, live plan, presets and the measurement thread.

:class:`AcquisitionSession` lives in the interface thread. It keeps the
configuration being edited and recomputes its plan whenever the configuration,
the spectrometer or the processing change. ``start()`` copies the processor
and the background of :class:`ProcessingSession` and runs a
:class:`MeasurementRunner` in its own ``QThread``; the notifications of the
runner become queued signals, and the questions of the runner (cover and
uncover the arm) wait on a ``threading.Event`` that ``answer_prompt()`` and
``cancel()`` release, never on a blocking connection to the interface.
"""

import dataclasses
import enum
import logging
import os
import tempfile
import threading
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QStandardPaths, QThread, Signal, Slot

from hfoct.acquisition import presets as preset_files
from hfoct.acquisition.config import ExplicitLineTimes, MeasurementConfig
from hfoct.acquisition.errors import (
    MeasurementConfigError,
    MeasurementSetupError,
    PresetError,
    StorageError,
)
from hfoct.acquisition.plan import MeasurementPlan, PlanContext, plan_measurement
from hfoct.acquisition.preferences import AcquisitionPreferences
from hfoct.acquisition.runner import (
    MeasurementPhase,
    MeasurementProgress,
    MeasurementRunner,
    MeasurementSummary,
    RunStatus,
    TakeResult,
    _free_disk_bytes,
    _now,
)
from hfoct.processing import BackgroundReference, ProcessingError, Processor
from hfoct.spectrometer import NotConnectedError
from hfoct.spectrometer.timing import Clock

if TYPE_CHECKING:
    from hfoct.processing import ProcessingSession
    from hfoct.spectrometer import SpectrometerSession

logger = logging.getLogger(__name__)

DEFAULT_SHUTDOWN_TIMEOUT_S = 10.0
PROMPT_POLL_S = 0.1
"""How often a pending question checks ``cancel`` besides its own event."""
PRESETS_SUBDIR = ("presets", "acquisition")


def default_presets_dir() -> Path:
    """Return ``<AppConfigLocation>/presets/acquisition``.

    Returns:
        The folder of the presets of the application.

    """
    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppConfigLocation
    )
    base = Path(location) if location else Path.home() / ".hfoct"
    return base.joinpath(*PRESETS_SUBDIR)


def default_config(operator: str = "") -> MeasurementConfig:
    """Return the configuration offered when there is no previous one.

    Args:
        operator: Operator to fill in.

    Returns:
        A single point at 100 µs with the default rules.

    """
    return MeasurementConfig(sweep=ExplicitLineTimes((100.0,)), operator=operator)


class _Prompt:
    """A pending question of the runner, answered from the interface thread."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.answer = False


@dataclass(eq=False)
class _Run:
    """State of one ``start()`` shared with the measurement thread.

    It holds no reference to the session, so the measurement thread never
    keeps a ``QObject`` alive.
    """

    runner: MeasurementRunner
    config: MeasurementConfig
    processor: Processor | None
    background: BackgroundReference | None
    confirm_no_raw: bool
    cancel: threading.Event = dataclasses.field(default_factory=threading.Event)
    stop: threading.Event = dataclasses.field(default_factory=threading.Event)
    prompt: _Prompt | None = None
    lock: threading.Lock = dataclasses.field(default_factory=threading.Lock)

    def request_cancel(self) -> None:
        """Set ``cancel`` and release a pending question with «no»."""
        with self.lock:
            self.cancel.set()
            prompt = self.prompt
        if prompt is not None:
            prompt.answer = False
            prompt.event.set()

    def answer(self, ok: bool) -> bool:
        """Answer the pending question; returns whether there was one."""
        with self.lock:
            prompt = self.prompt
        if prompt is None or prompt.event.is_set():
            return False
        prompt.answer = ok
        prompt.event.set()
        return True


class AcquisitionSession(QObject):
    """Observable state of the acquisition, with its measurement thread.

    See *Gestión de Estado* and *Interfaces Internas* in ``adquisicion.md``.
    Every ``start()`` ends with exactly one ``finished``: with the summary
    of the runner, or with a summary without folder (``folder=None``) if it
    was cancelled before creating it or could not start.

    Signals:
        stateChanged(State): The state changed.
        configChanged(object): New draft (``MeasurementConfig``).
        planChanged(object): New plan (``MeasurementPlan``).
        progressChanged(object): Progress (``MeasurementProgress``), at most
            10 times per second.
        takeFinished(object): A take was confirmed, skipped or failed
            (``TakeResult``).
        promptRequested(str): The arm must be covered or uncovered.
        warningIssued(str): Warning during the execution.
        finished(object): The measurement ended (``MeasurementSummary``).
        presetsChanged(list): Names of the saved presets.
        dataRootChanged(str): Folder of the measurements.
        errorOccurred(str): Error for the user, in Spanish.

    """

    class State(enum.Enum):
        """State of the acquisition (*Gestión de Estado*)."""

        IDLE = "idle"
        """Editing the configuration."""
        STARTING = "starting"
        """Waiting for the reservation and planning again."""
        WAITING_USER = "waiting_user"
        """A question (cover or uncover the arm) is pending."""
        RUNNING = "running"
        """Capturing backgrounds or measuring takes."""
        STOPPING = "stopping"
        """Finishing (``request_stop``) or cancelling the take in progress."""
        FINISHED = "finished"
        """``summary`` available."""

    stateChanged = Signal(object)
    configChanged = Signal(object)
    planChanged = Signal(object)
    progressChanged = Signal(object)
    takeFinished = Signal(object)
    promptRequested = Signal(str)
    warningIssued = Signal(str)
    finished = Signal(object)
    presetsChanged = Signal(list)
    dataRootChanged = Signal(str)
    errorOccurred = Signal(str)

    # Measurement thread -> interface thread (queued: the session lives there).
    _phaseReported = Signal(object, object)
    _planReported = Signal(object, object)
    _progressReported = Signal(object, object)
    _takeReported = Signal(object, object)
    _warningReported = Signal(object, str)
    _promptReported = Signal(object, str)
    _runEnded = Signal(object, object, str)
    # Interface thread -> measurement thread.
    _runRequested = Signal(object)

    def __init__(  # noqa: PLR0913
        self,
        spectrometer: "SpectrometerSession",
        processing: "ProcessingSession",
        preferences: AcquisitionPreferences | None = None,
        presets_dir: str | Path | None = None,
        parent: QObject | None = None,
        *,
        clock: Clock | None = None,
        reserve_timeout_s: float = 5.0,
    ) -> None:
        """Create the session in the interface thread and start its thread.

        Args:
            spectrometer: Session that grants the reservation.
            processing: Session whose ``processor`` and ``background`` are
                copied by ``start()`` and that receives the captured
                background at the end.
            preferences: Data folder, operator, last configuration and cost
                model; ``None`` uses the defaults.
            presets_dir: Folder of the presets; ``None`` uses
                ``<AppConfigLocation>/presets/acquisition``.
            parent: Qt parent.
            clock: Clock of ``Frame.line_times_s``. ``None`` uses the clock of
                the driver of ``spectrometer.controller`` (the ``VirtualClock``
                of the tests), or ``time.perf_counter``.
            reserve_timeout_s: How long the runner waits for the live view to
                release the spectrometer.

        """
        super().__init__(parent)
        prefs = preferences if preferences is not None else AcquisitionPreferences()
        self._spectrometer = spectrometer
        self._processing = processing
        self._cost = prefs.cost
        self._data_root = prefs.data_root
        self._presets_dir = (
            Path(presets_dir) if presets_dir is not None else default_presets_dir()
        )
        self._clock = clock if clock is not None else _driver_clock(spectrometer)
        self._reserve_timeout_s = reserve_timeout_s
        self._config = (
            prefs.last_config
            if prefs.last_config is not None
            else default_config(prefs.operator)
        )
        self._state = self.State.IDLE
        self._plan = self._compute_plan()
        self._progress: MeasurementProgress | None = None
        self._summary: MeasurementSummary | None = None
        self._prompt_message: str | None = None
        self._error_message = ""
        self._presets = preset_files.list_presets(self._presets_dir)
        self._run: _Run | None = None
        self._shut_down = False

        for signal in (
            spectrometer.infoChanged,
            spectrometer.settingsChanged,
            processing.processorChanged,
            processing.backgroundChanged,
        ):
            signal.connect(self._replan)
        self._phaseReported.connect(self._on_phase)
        self._planReported.connect(self._on_plan)
        self._progressReported.connect(self._on_progress)
        self._takeReported.connect(self._on_take)
        self._warningReported.connect(self._on_warning)
        self._promptReported.connect(self._on_prompt)
        self._runEnded.connect(self._on_run_ended)

        self._thread = QThread()
        self._thread.setObjectName("acquisition")
        self._worker = _MeasurementWorker(self)
        self._worker.moveToThread(self._thread)
        self._runRequested.connect(self._worker.run)
        self._thread.start()

    # -- properties ------------------------------------------------------------

    @property
    def state(self) -> "AcquisitionSession.State":
        """State of the acquisition."""
        return self._state

    @property
    def config(self) -> MeasurementConfig:
        """Configuration being edited (the draft)."""
        return self._config

    @property
    def plan(self) -> MeasurementPlan:
        """Plan of the draft; during a measurement, the plan with the device."""
        return self._plan

    @property
    def progress(self) -> MeasurementProgress | None:
        """Last progress of the measurement in progress, or ``None``."""
        return self._progress

    @property
    def summary(self) -> MeasurementSummary | None:
        """Result of the last measurement, or ``None``."""
        return self._summary

    @property
    def prompt_message(self) -> str | None:
        """Question pending in ``WAITING_USER``, or ``None``."""
        return self._prompt_message

    @property
    def presets(self) -> list[str]:
        """Names of the saved presets."""
        return list(self._presets)

    @property
    def presets_dir(self) -> Path:
        """Folder of the presets."""
        return self._presets_dir

    @property
    def data_root(self) -> str:
        """Folder where the measurement folders are created."""
        return self._data_root

    @property
    def error_message(self) -> str:
        """Last message sent with ``errorOccurred``."""
        return self._error_message

    @property
    def connected(self) -> bool:
        """Whether the spectrometer is connected (``start()`` needs it)."""
        return self._spectrometer.info is not None

    @property
    def editable(self) -> bool:
        """Whether the configuration and the presets can change (IDLE, FINISHED)."""
        return self._state in {self.State.IDLE, self.State.FINISHED}

    @property
    def preferences(self) -> AcquisitionPreferences:
        """The preferences to persist: folder, operator, draft and cost model."""
        return AcquisitionPreferences(
            data_root=self._data_root,
            operator=self._config.operator,
            last_config=self._config,
            cost=self._cost,
        )

    # -- configuration -------------------------------------------------------------

    def set_config(self, config: MeasurementConfig) -> None:
        """Replace the draft and recompute the plan.

        From ``FINISHED`` it also goes back to ``IDLE``.

        Args:
            config: New draft.

        Raises:
            TypeError: If ``config`` is not a ``MeasurementConfig``.
            RuntimeError: Outside ``IDLE`` and ``FINISHED``, or after
                :meth:`shutdown`.

        """
        if not isinstance(config, MeasurementConfig):
            msg = f"config must be MeasurementConfig, got {type(config).__name__}"
            raise TypeError(msg)
        self._check_editable("set_config()")
        changed = config != self._config
        self._config = config
        if self._state is self.State.FINISHED:
            self._set_state(self.State.IDLE)
        if changed:
            self.configChanged.emit(config)
            self._replan()

    def set_data_root(self, path: str | Path) -> None:
        """Change the folder of the measurements, creating it if needed.

        Args:
            path: New folder.

        Raises:
            StorageError: If it cannot be created or written.
            RuntimeError: Outside ``IDLE`` and ``FINISHED``.

        """
        self._check_editable("set_data_root()")
        folder = Path(path).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(prefix=".hfoct-", dir=folder)
            os.close(fd)
            Path(probe).unlink()
        except OSError as error:
            msg = f"No se puede escribir en la carpeta {folder}: {error}"
            raise StorageError(msg) from error
        text = str(folder)
        if text != self._data_root:
            self._data_root = text
            self.dataRootChanged.emit(text)
            self._replan()

    # -- presets ---------------------------------------------------------------------

    def save_preset(self, name: str) -> Path:
        """Save the draft as a preset of the presets folder.

        Args:
            name: Bare name, without ``.json``.

        Returns:
            The file written.

        Raises:
            PresetError: If the name is empty or the file cannot be written.

        """
        name = _preset_name(name)
        path = preset_files.save_preset(self._config, name, directory=self._presets_dir)
        self._refresh_presets()
        return path

    def load_preset(self, name: str) -> None:
        """Load a preset of the presets folder as the draft.

        Args:
            name: Bare name, without ``.json``.

        Raises:
            PresetError: If it is missing or invalid; nothing changes.
            RuntimeError: Outside ``IDLE`` and ``FINISHED``.

        """
        self._check_editable("load_preset()")
        name = _preset_name(name)
        self.set_config(preset_files.load_preset(name, directory=self._presets_dir))

    def delete_preset(self, name: str) -> None:
        """Delete a preset of the presets folder.

        Args:
            name: Bare name, without ``.json``.

        Raises:
            PresetError: If it does not exist or cannot be deleted.

        """
        path = preset_files.preset_path(_preset_name(name), self._presets_dir)
        try:
            path.unlink()
        except OSError as error:
            msg = f"No se pudo borrar el preset {path.name}: {error}"
            raise PresetError(msg) from error
        self._refresh_presets()

    def import_preset(self, path: str | Path) -> None:
        """Load a preset from any file and copy it to the presets folder.

        Args:
            path: The JSON file.

        Raises:
            PresetError: If it is invalid or cannot be copied; nothing changes.
            RuntimeError: Outside ``IDLE`` and ``FINISHED``.

        """
        self._check_editable("import_preset()")
        source = Path(path)
        config = preset_files.load_preset(source)
        preset_files.save_preset(config, source.stem, directory=self._presets_dir)
        self._refresh_presets()
        self.set_config(config)

    def export_preset(self, path: str | Path) -> Path:
        """Save the draft as a preset in any file.

        Args:
            path: Destination; ``.json`` is added if missing.

        Returns:
            The file written.

        Raises:
            PresetError: If it cannot be written.

        """
        return preset_files.save_preset(self._config, Path(path))

    # -- measurement -------------------------------------------------------------------

    def start(self, *, confirm_no_raw: bool = False) -> None:
        """Copy the processor and the background, and start the measurement thread.

        Does not block. The draft is replanned with the device at once.

        Args:
            confirm_no_raw: The user accepted not saving the raw signal (V11).

        Raises:
            RuntimeError: Outside ``IDLE`` and ``FINISHED``, or after
                :meth:`shutdown`.
            NotConnectedError: If the spectrometer is not connected.
            MeasurementConfigError: If the plan has errors, or the raw signal
                is not saved without ``confirm_no_raw``.

        """
        self._check_editable("start()")
        if not self.connected:
            msg = "Hay que conectar el espectrómetro antes de medir"
            raise NotConnectedError(msg)
        processor = self._processing.processor
        background = self._processing.background
        plan = self._compute_plan(processor, background)
        self._plan = plan
        self.planChanged.emit(plan)
        if not plan.ok:
            details = "; ".join(str(issue) for issue in plan.errors)
            msg = f"El plan tiene errores: {details}"
            raise MeasurementConfigError(msg, plan.errors)
        save = self._config.save
        if not save.raw and not confirm_no_raw:
            msg = "Sin señal cruda no se podrá reprocesar: hay que confirmarlo"
            raise MeasurementConfigError(
                msg, tuple(issue for issue in plan.issues if issue.code == "V11")
            )
        runner = MeasurementRunner(
            self._spectrometer,
            self._data_root,
            listener=_SessionListener(self),
            cost=self._cost,
            clock=self._clock,
            reserve_timeout_s=self._reserve_timeout_s,
        )
        run = _Run(runner, self._config, processor, background, confirm_no_raw)
        self._run = run
        self._progress = None
        self._summary = None
        self._prompt_message = None
        self._set_state(self.State.STARTING)
        logger.info("Medición %s: inicio pedido", self._config.name)
        self._runRequested.emit(run)

    def answer_prompt(self, ok: bool) -> None:  # noqa: FBT001
        """Answer the pending question; ``False`` cancels the measurement.

        Args:
            ok: ``True`` for «Continuar», ``False`` for «Cancelar medición».

        Raises:
            RuntimeError: Outside ``WAITING_USER``.

        """
        run = self._run
        if self._state is not self.State.WAITING_USER or run is None:
            msg = f"answer_prompt() en estado {self._state.value}"
            raise RuntimeError(msg)
        self._prompt_message = None
        if not ok:
            self.cancel()
            return
        run.answer(True)  # noqa: FBT003
        self._set_state(self.State.RUNNING)

    def request_stop(self) -> None:
        """Stop after the take in progress (``STOPPED``); only in ``RUNNING``."""
        run = self._run
        if self._state is not self.State.RUNNING or run is None:
            return
        run.stop.set()
        self._set_state(self.State.STOPPING)

    def cancel(self) -> None:
        """Cancel at once (``CANCELLED``); the take in progress is not saved.

        Idempotent. In ``STARTING`` it waits for the reservation and goes back
        to ``IDLE`` without creating the folder.
        """
        run = self._run
        if run is None or run.cancel.is_set():
            return
        run.request_cancel()
        self._prompt_message = None
        if self._state in {self.State.WAITING_USER, self.State.RUNNING}:
            self._set_state(self.State.STOPPING)

    def new_measurement(self) -> None:
        """Go from ``FINISHED`` to ``IDLE``, keeping the configuration."""
        if self._state is self.State.FINISHED:
            self._set_state(self.State.IDLE)

    def shutdown(self, timeout_s: float = DEFAULT_SHUTDOWN_TIMEOUT_S) -> None:
        """Cancel and wait for the measurement thread; idempotent.

        With a measurement in progress the application first calls
        ``cancel()`` and waits for ``finished`` (asynchronous close), so this
        call does not expire while a long take is confirmed.

        Args:
            timeout_s: How long to wait for the measurement thread.

        """
        if self._shut_down:
            return
        self._shut_down = True
        for signal in (
            self._spectrometer.infoChanged,
            self._spectrometer.settingsChanged,
            self._processing.processorChanged,
            self._processing.backgroundChanged,
        ):
            try:
                signal.disconnect(self._replan)
            except RuntimeError, TypeError:
                logger.debug("Señal ya desconectada: %s", signal)
        run = self._run
        if run is not None:
            run.request_cancel()
        self._thread.quit()
        if not self._thread.wait(max(1, round(timeout_s * 1000))):
            logger.warning("El hilo de medición no terminó a tiempo")

    # -- slots of the measurement thread -------------------------------------------

    @Slot(object, object)
    def _on_phase(self, run: _Run, phase: MeasurementPhase) -> None:
        if run is not self._run or run.cancel.is_set():
            return
        if phase in {MeasurementPhase.BACKGROUND, MeasurementPhase.RUNNING} and (
            self._state is self.State.STARTING
        ):
            self._set_state(self.State.RUNNING)

    @Slot(object, object)
    def _on_plan(self, run: _Run, plan: MeasurementPlan) -> None:
        if run is self._run:
            self._plan = plan
            self.planChanged.emit(plan)

    @Slot(object, object)
    def _on_progress(self, run: _Run, progress: MeasurementProgress) -> None:
        if run is self._run:
            self._progress = progress
            self.progressChanged.emit(progress)

    @Slot(object, object)
    def _on_take(self, run: _Run, result: TakeResult) -> None:
        if run is self._run:
            self.takeFinished.emit(result)

    @Slot(object, str)
    def _on_warning(self, run: _Run, message: str) -> None:
        if run is self._run:
            self.warningIssued.emit(message)

    @Slot(object, str)
    def _on_prompt(self, run: _Run, message: str) -> None:
        if run is not self._run or run.cancel.is_set():
            return
        self._prompt_message = message
        self._set_state(self.State.WAITING_USER)
        self.promptRequested.emit(message)

    @Slot(object, object, str)
    def _on_run_ended(
        self, run: _Run, summary: MeasurementSummary | None, error: str
    ) -> None:
        if run is not self._run:
            return
        self._run = None
        self._prompt_message = None
        if summary is None:  # it could not start: no folder
            stamp = _now().isoformat()
            summary = MeasurementSummary(
                folder=None,
                status=RunStatus.CANCELLED if run.cancel.is_set() else RunStatus.FAILED,
                takes=(),
                started_at=stamp,
                finished_at=stamp,
                duration_s=0.0,
                bytes_written=0,
                estimate=None,
                warnings=(),
                error=error,
            )
        self._summary = summary
        self._hand_over_background(summary)
        if summary.folder is None:
            self._set_state(self.State.IDLE)
            self._replan()
        else:
            self._set_state(self.State.FINISHED)
        if error:
            self._report(error)
        self.finished.emit(summary)

    # -- internals -----------------------------------------------------------------

    def _hand_over_background(self, summary: MeasurementSummary) -> None:
        reference = summary.session_background
        if reference is None or self._shut_down:
            return
        try:
            self._processing.set_background(reference)
        except (ProcessingError, TypeError) as error:
            logger.exception("No se pudo entregar el fondo capturado")
            self._report(f"No se pudo usar el fondo capturado en la vista: {error}")

    def _compute_plan(
        self,
        processor: Processor | None = None,
        background: BackgroundReference | None = None,
    ) -> MeasurementPlan:
        processing = self._processing
        data_root = Path(self._data_root)
        return plan_measurement(
            self._config,
            PlanContext(
                info=self._spectrometer.info,
                current_settings=self._spectrometer.settings,
                processor=processor if processor is not None else processing.processor,
                background=background
                if background is not None
                else processing.background,
                free_disk_bytes=_free_disk_bytes(data_root),
                cost=self._cost,
                data_root=data_root,
            ),
        )

    @Slot()
    def _replan(self, *_: object) -> None:
        # During a measurement the plan is the runner's, with the device.
        if not self.editable or self._shut_down:
            return
        self._plan = self._compute_plan()
        self.planChanged.emit(self._plan)

    def _refresh_presets(self) -> None:
        self._presets = preset_files.list_presets(self._presets_dir)
        self.presetsChanged.emit(list(self._presets))

    def _check_editable(self, what: str) -> None:
        if self._shut_down:
            msg = "La sesión de adquisición ya se cerró (shutdown)"
            raise RuntimeError(msg)
        if not self.editable:
            msg = f"{what} en estado {self._state.value}"
            raise RuntimeError(msg)

    def _set_state(self, state: "AcquisitionSession.State") -> None:
        if state is self._state:
            return
        self._state = state
        self.stateChanged.emit(state)

    def _report(self, message: str) -> None:
        self._error_message = message
        self.errorOccurred.emit(message)


class _SessionListener:
    """Listener of the runner: posts every notification to the session.

    It runs in the measurement thread and keeps only a weak reference to the
    session: a cycle would leave the ``QObject`` to the cyclic garbage
    collector, which may run in any thread.
    """

    def __init__(self, session: AcquisitionSession) -> None:
        self._session = weakref.ref(session)
        self.run: _Run | None = None

    def _post(self, signal_name: str, *args: object) -> None:
        session = self._session()
        if session is not None and self.run is not None:
            getattr(session, signal_name).emit(self.run, *args)

    def on_phase(self, phase: MeasurementPhase) -> None:
        self._post("_phaseReported", phase)

    def on_plan(self, plan: MeasurementPlan) -> None:
        self._post("_planReported", plan)

    def on_progress(self, progress: MeasurementProgress) -> None:
        self._post("_progressReported", progress)

    def on_take(self, result: TakeResult) -> None:
        self._post("_takeReported", result)

    def on_warning(self, message: str) -> None:
        self._post("_warningReported", message)

    def ask(self, message: str) -> bool:
        """Post the question and wait for ``answer_prompt()`` or ``cancel()``."""
        run = self.run
        if run is None:
            msg = "Pregunta fuera de una medición"
            raise RuntimeError(msg)
        prompt = _Prompt()
        with run.lock:
            if run.cancel.is_set():
                return False
            run.prompt = prompt
        try:
            self._post("_promptReported", message)
            while not prompt.event.wait(PROMPT_POLL_S):
                if run.cancel.is_set():
                    return False
                if self._session() is None:
                    msg = "La sesión de adquisición ya no existe"
                    raise RuntimeError(msg)
            return prompt.answer and not run.cancel.is_set()
        finally:
            with run.lock:
                run.prompt = None


class _MeasurementWorker(QObject):
    """Runs one measurement at a time in the measurement thread."""

    def __init__(self, session: AcquisitionSession) -> None:
        super().__init__()
        self._session = weakref.ref(session)

    @Slot(object)
    def run(self, run: _Run) -> None:
        summary: MeasurementSummary | None = None
        error = ""
        listener = run.runner._listener  # noqa: SLF001
        if isinstance(listener, _SessionListener):
            listener.run = run
        try:
            summary = run.runner.run(
                run.config,
                processor=run.processor,
                background=run.background,
                cancel=run.cancel,
                stop=run.stop,
                confirm_no_raw=run.confirm_no_raw,
            )
        except MeasurementSetupError as setup_error:
            logger.warning("La medición no pudo empezar: %s", setup_error)
            error = str(setup_error)
        except Exception as unexpected:
            logger.exception("Error inesperado al iniciar la medición")
            error = f"Error inesperado al iniciar la medición: {unexpected}"
        if summary is not None and summary.error:
            error = f"La medición terminó ({summary.status.value}): {summary.error}"
        session = self._session()
        if session is not None:
            session._runEnded.emit(run, summary, error)  # noqa: SLF001


def _driver_clock(spectrometer: object) -> Clock | None:
    controller = getattr(spectrometer, "controller", spectrometer)
    driver = getattr(controller, "driver", None)
    return getattr(driver, "clock", None)


def _preset_name(name: str) -> str:
    name = name.strip()
    if not name or any(sep in name for sep in "/\\"):
        msg = f"Nombre de preset inválido: {name!r}"
        raise PresetError(msg)
    return name.removesuffix(preset_files.PRESET_SUFFIX)

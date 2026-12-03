"""Execution of a measurement without Qt: ``MeasurementRunner`` (A4–A8).

The runner blocks in the calling thread (the measurement thread of
``AcquisitionSession``, or a script) and reports through a
:class:`MeasurementListener`. Before the folder exists it raises
:class:`MeasurementSetupError`; afterwards it never raises (except
``KeyboardInterrupt``, re-raised after closing the manifest) and returns a
:class:`MeasurementSummary`.
"""

import dataclasses
import enum
import logging
import math
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from hfoct.acquisition.config import MeasurementConfig
from hfoct.acquisition.errors import MeasurementSetupError, StorageError
from hfoct.acquisition.plan import (
    CostModel,
    Estimate,
    MeasurementPlan,
    PlanContext,
    Take,
    plan_measurement,
)
from hfoct.acquisition.provenance import software_info, spectrometer_info
from hfoct.acquisition.store import (
    FORMAT,
    FORMAT_VERSION,
    BackgroundEntry,
    Hdf5Store,
    MeasurementStore,
    TakeWriter,
    background_group,
)
from hfoct.processing import (
    FRAME_MEAN_LINES,
    PROCESSING_VERSION,
    BackgroundReference,
    ProcessingError,
    Processor,
)
from hfoct.spectrometer import (
    CommandRejectedError,
    Frame,
    LinesLostError,
    ReadCancelledError,
    ReadTimeoutError,
    SensorSettings,
    SpectrometerError,
    SpectrometerInfo,
    SpectrometerReservation,
)
from hfoct.spectrometer.settings import US_PER_S
from hfoct.spectrometer.timing import SYSTEM_CLOCK, Clock, SystemClock

logger = logging.getLogger(__name__)

OWNER = "acquisition"
DEFAULT_RESERVE_TIMEOUT_S = 5.0
PROGRESS_INTERVAL_S = 0.1
"""At most 10 progress notifications per second."""
WAIT_STEP_S = 0.1
"""Cancellation is checked at least this often while waiting."""
RATE_LATENCY_S = 0.005
"""Read latency allowed by the rate check (A7); an assumption to calibrate."""
PROCESSING_PORTION_LINES = 1000
"""Lines processed together when the transform is saved (A5)."""
CLOCK_JUMP_WARNING_S = 1.0
HFOCT_LOGGER = "hfoct"


class MeasurementPhase(enum.Enum):
    """What the runner is doing."""

    RESERVING = "reserving"
    BACKGROUND = "background"
    RUNNING = "running"
    FINALIZING = "finalizing"


class RunStatus(enum.Enum):
    """How a measurement ended; the value is the ``status`` of the manifest."""

    COMPLETED = "completed"
    STOPPED = "stopped"
    CANCELLED = "cancelled"
    ABORTED = "aborted"
    FAILED = "failed"


class TakeStatus(enum.Enum):
    """How a take ended; the value is the ``status`` of its file and entry."""

    OK = "ok"
    OK_WITH_LOSS = "ok_with_loss"
    PROCESSING_FAILED = "processing_failed"
    SKIPPED = "skipped"
    FAILED = "failed"
    """Not saved, because of the error that ended the measurement."""


@dataclass(frozen=True)
class MeasurementProgress:
    """Progress of a running measurement.

    Attributes:
        phase: What the runner is doing.
        take_index: Take in progress, or ``None`` outside the takes.
        n_takes: Takes of the plan.
        settings: Settings of the take or background in progress.
        lines_read: Lines read of the current take.
        n_lines: Lines of the current take.
        attempt: Attempt of the current take, from 1.
        elapsed_s: Time since the start of the measurement.
        remaining_s: Estimated time left.
        bytes_written: Bytes confirmed on disk.
        folder: Folder of the measurement.

    """

    phase: MeasurementPhase
    take_index: int | None
    n_takes: int
    settings: SensorSettings | None
    lines_read: int
    n_lines: int
    attempt: int
    elapsed_s: float
    remaining_s: float
    bytes_written: int
    folder: Path | None


@dataclass(frozen=True)
class TakeResult:
    """Result of one take.

    Attributes:
        index: Take index (execution order).
        status: How it ended.
        attempts: Attempts made.
        error: Last error, in Spanish, or ``None``.
        file: File relative to the folder, or ``None`` if not saved.
        lost_lines: ``Frame.lost_lines``.
        observed_line_time_us: Observed line period (A7); ``NaN`` with fewer
            than 2 observations.
        rate_ok: Whether the observed rate is within tolerance.
        edge_peak_fraction: Fraction of lines whose peak is on the edge of
            the band; ``NaN`` without peaks.
        background_stale: The background of the take was captured with other
            settings.
        duration_s: Time from the first attempt to the confirmation.

    """

    index: int
    status: TakeStatus
    attempts: int
    error: str | None = None
    file: str | None = None
    lost_lines: int = 0
    observed_line_time_us: float = math.nan
    rate_ok: bool = True
    edge_peak_fraction: float = math.nan
    background_stale: bool = False
    duration_s: float = 0.0

    @property
    def saved(self) -> bool:
        """Whether the take file was confirmed."""
        return self.file is not None


@dataclass(frozen=True, eq=False)
class MeasurementSummary:
    """What a measurement left on disk.

    Attributes:
        folder: Folder of the measurement, or ``None`` if it was cancelled
            before creating it.
        status: How it ended.
        takes: Result of each take attempted, in order.
        started_at: Local start time, ISO 8601 with time zone.
        finished_at: Local end time, ISO 8601 with time zone.
        duration_s: Duration measured with the monotonic clock.
        bytes_written: Bytes confirmed on disk.
        estimate: Estimate of the plan, to compare.
        warnings: Warnings issued during the execution.
        error: Error that ended the measurement, if any.
        backgrounds: Backgrounds captured or copied, by key.
        session_background: Captured background whose settings match the
            restored ones; the session may hand it to ``set_background()``.

    """

    folder: Path | None
    status: RunStatus
    takes: tuple[TakeResult, ...]
    started_at: str
    finished_at: str
    duration_s: float
    bytes_written: int
    estimate: Estimate | None
    warnings: tuple[str, ...]
    error: str | None = None
    backgrounds: tuple[BackgroundReference, ...] = ()
    session_background: BackgroundReference | None = None

    @property
    def n_ok(self) -> int:
        """Takes saved (with or without losses or processing)."""
        return sum(1 for t in self.takes if t.saved)

    @property
    def n_skipped(self) -> int:
        """Takes skipped after their retries."""
        return sum(1 for t in self.takes if t.status is TakeStatus.SKIPPED)

    @property
    def lost_lines_total(self) -> int:
        """Lines lost in the saved takes."""
        return sum(t.lost_lines for t in self.takes if t.saved)

    @property
    def rate_warnings(self) -> int:
        """Saved takes with the rate out of tolerance."""
        return sum(1 for t in self.takes if t.saved and not t.rate_ok)


class MeasurementListener(Protocol):
    """Notifications of the runner; every method is optional.

    They run in the runner thread. ``AcquisitionSession`` turns them into
    queued signals; ``ask`` waits on a ``threading.Event`` released by
    ``answer_prompt()`` or ``cancel()``.
    """

    def on_phase(self, phase: MeasurementPhase) -> None:
        """The phase changed."""

    def on_plan(self, plan: MeasurementPlan) -> None:
        """The plan was recomputed with the reserved device."""

    def on_progress(self, progress: MeasurementProgress) -> None:
        """Progress, at most 10 times per second."""

    def on_take(self, result: TakeResult) -> None:
        """A take was confirmed, skipped or failed."""

    def on_warning(self, message: str) -> None:
        """A warning during the execution."""

    def ask(self, message: str) -> bool:
        """Ask the user (cover or uncover the arm); ``False`` cancels."""
        ...


class ReservationProvider(Protocol):
    """Anything that grants a reservation: ``SpectrometerController`` or the session."""

    def reserve(
        self,
        owner: str,
        *,
        preemptible: bool = False,
        lock_settings: bool = False,
        timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S,
    ) -> SpectrometerReservation:
        """Grant the exclusive reservation."""
        ...


class ConsoleListener:
    """Listener for scripts: logs the progress and asks with ``input()``."""

    def __init__(
        self,
        *,
        auto_confirm: bool = False,
        input_fn: Callable[[str], str] = input,
        progress_interval_s: float = 1.0,
    ) -> None:
        """Create the listener.

        Args:
            auto_confirm: Answer every question with yes, without asking.
            input_fn: Reads the answer; ``input`` by default.
            progress_interval_s: Minimum time between two progress lines.

        """
        self._auto_confirm = auto_confirm
        self._input = input_fn
        self._interval_s = progress_interval_s
        self._last = -math.inf
        self._log = logging.getLogger("hfoct.acquisition.console")

    def on_phase(self, phase: MeasurementPhase) -> None:
        """Log the phase.

        Args:
            phase: New phase.

        """
        self._log.info("Fase: %s", phase.value)

    def on_progress(self, progress: MeasurementProgress) -> None:
        """Log the progress, at most once per ``progress_interval_s``.

        Args:
            progress: Current progress.

        """
        now = time.monotonic()
        if now - self._last < self._interval_s or progress.take_index is None:
            return
        self._last = now
        self._log.info(
            "Toma %d de %d: %d/%d líneas (intento %d) · %.1f s · ≈ %.1f s restantes",
            progress.take_index + 1,
            progress.n_takes,
            progress.lines_read,
            progress.n_lines,
            progress.attempt,
            progress.elapsed_s,
            progress.remaining_s,
        )

    def on_take(self, result: TakeResult) -> None:
        """Log the result of a take.

        Args:
            result: Result of the take.

        """
        self._log.info(
            "Toma %d: %s (%d intento(s), %d perdidas, ritmo %s)%s",
            result.index,
            result.status.value,
            result.attempts,
            result.lost_lines,
            "ok" if result.rate_ok else "fuera de tolerancia",
            f": {result.error}" if result.error else "",
        )

    def on_warning(self, message: str) -> None:
        """Log a warning.

        Args:
            message: Warning in Spanish.

        """
        self._log.warning("%s", message)

    def ask(self, message: str) -> bool:
        """Ask on the console; an answer of ``n`` cancels.

        Args:
            message: Question in Spanish.

        Returns:
            ``False`` if the user answers ``n`` or ``no``.

        """
        if self._auto_confirm:
            self._log.info("%s (confirmado automáticamente)", message)
            return True
        answer = self._input(f"{message} [Enter: continuar, n: cancelar] ")
        return answer.strip().lower() not in {"n", "no"}


class AutoConfirmListener:
    """Listener that answers yes to every question and logs it."""

    def ask(self, message: str) -> bool:
        """Answer yes.

        Args:
            message: Question in Spanish.

        Returns:
            ``True``.

        """
        logger.info("%s (confirmado automáticamente)", message)
        return True


@dataclass(frozen=True)
class RateCheck:
    """Result of the rate check of one take (A7).

    Attributes:
        observed_line_time_us: ``T_obs``, in µs; ``NaN`` with fewer than 2
            observations.
        rate_ok: ``|r_fin − r_ini| ≤ max(tolerance · Δ · T_nom, 5 ms)``;
            ``True`` when it cannot be checked.
        deviation_s: ``r_fin − r_ini``, in s; ``NaN`` when not checked.

    """

    observed_line_time_us: float
    rate_ok: bool
    deviation_s: float


def check_rate(
    times_s: Sequence[float] | np.ndarray,
    lines: Sequence[int] | np.ndarray,
    line_time_us: int,
    tolerance: float,
    *,
    latency_s: float = RATE_LATENCY_S,
) -> RateCheck:
    """Compare the observed line rate with the nominal one (A7).

    ``r_j = t_j − lines_j · T_nom``; ``r_ini`` and ``r_fin`` are the minima of
    ``r`` over the first and the last quarter of the observations, and ``Δ``
    the lines between both.

    Args:
        times_s: Clock time of each ``progress`` call.
        lines: Lines read at each call.
        line_time_us: Applied ``ltm``.
        tolerance: Relative deviation accepted.
        latency_s: Latency always accepted.

    Returns:
        The observed period and whether it is within tolerance.

    """
    t = np.asarray(times_s, dtype=np.float64)
    n = np.asarray(lines, dtype=np.float64)
    if t.size < 2:  # noqa: PLR2004
        return RateCheck(math.nan, rate_ok=True, deviation_s=math.nan)
    period_s = line_time_us / US_PER_S
    r = t - n * period_s
    quarter = max(1, t.size // 4)
    first = int(np.argmin(r[:quarter]))
    last = t.size - quarter + int(np.argmin(r[-quarter:]))
    delta = n[last] - n[first]
    if delta <= 0:
        return RateCheck(math.nan, rate_ok=True, deviation_s=math.nan)
    deviation = float(r[last] - r[first])
    observed = float((period_s + deviation / delta) * US_PER_S)
    rate_ok = bool(abs(deviation) <= max(tolerance * delta * period_s, latency_s))
    return RateCheck(observed, rate_ok=rate_ok, deviation_s=deviation)


def _clock_of(spectrometer: object) -> Clock:
    driver = getattr(spectrometer, "driver", None)
    clock = getattr(driver, "clock", None)
    return clock if clock is not None else SYSTEM_CLOCK


def _free_disk_bytes(path: Path) -> int | None:
    for candidate in (path, *path.parents):
        if candidate.exists():
            try:
                return shutil.disk_usage(candidate).free
            except OSError:
                return None
    return None


def _now() -> datetime:
    return datetime.now().astimezone()


class _CancelledError(Exception):
    """The measurement was cancelled (event or prompt)."""


class _AbortError(Exception):
    """The measurement must end with ``status``; the take was not saved."""

    def __init__(self, message: str, status: RunStatus = RunStatus.ABORTED) -> None:
        self.status = status
        super().__init__(message)


class _RetriesExhaustedError(Exception):
    """A retriable error persisted after every retry, or the signal was lost."""

    def __init__(self, message: str, attempts: int) -> None:
        self.attempts = attempts
        super().__init__(message)


@dataclass
class _Read:
    frame: Frame
    obs_t_s: list[float]
    obs_lines: list[int]
    read_started_s: float
    read_finished_s: float
    attempts: int


class MeasurementRunner:
    """Runs a measurement on a spectrometer and saves it (flow of the SDS).

    Example:
        ``MeasurementRunner(controller, "D:/hfoct-datos",
        listener=ConsoleListener()).run(config, processor=processor)``.

    """

    def __init__(  # noqa: PLR0913
        self,
        spectrometer: ReservationProvider,
        data_root: str | Path,
        *,
        listener: object | None = None,
        cost: CostModel | None = None,
        store: MeasurementStore | None = None,
        clock: Clock | None = None,
        reserve_timeout_s: float = DEFAULT_RESERVE_TIMEOUT_S,
    ) -> None:
        """Create a runner; it does not reserve anything yet.

        Args:
            spectrometer: ``SpectrometerController`` or ``SpectrometerSession``.
            data_root: Folder where the measurement folder is created.
            listener: Object with some :class:`MeasurementListener` methods.
            cost: Coefficients of the estimates.
            store: Where to write; ``Hdf5Store(data_root)`` by default.
            clock: Clock of ``Frame.line_times_s``. By default the clock of
                ``spectrometer.driver`` if it has one (a ``VirtualClock`` in
                tests), or ``time.perf_counter``.
            reserve_timeout_s: How long to wait for the live view to release.

        """
        self._spectrometer = spectrometer
        self._data_root = Path(data_root)
        self._listener = listener
        self._cost = cost if cost is not None else CostModel()
        self._store_arg = store
        self._clock = clock if clock is not None else _clock_of(spectrometer)
        self._reserve_timeout_s = reserve_timeout_s

    @property
    def data_root(self) -> Path:
        """Folder where measurement folders are created."""
        return self._data_root

    def run(  # noqa: PLR0913
        self,
        config: MeasurementConfig,
        *,
        processor: Processor | None = None,
        background: BackgroundReference | None = None,
        cancel: threading.Event | None = None,
        stop: threading.Event | None = None,
        confirm_no_raw: bool = False,
    ) -> MeasurementSummary:
        """Reserve, plan again, capture backgrounds, measure and save.

        Args:
            config: The measurement.
            processor: Processing of the session; without it no peaks or
                transform can be saved (V17).
            background: Background of the session.
            cancel: Cancels at once; the take in progress is not saved.
            stop: Stops after the take in progress.
            confirm_no_raw: The user accepted not saving the raw signal (V11).

        Returns:
            What was left on disk. If ``cancel`` is set before the folder is
            created, a summary with ``folder=None`` and ``CANCELLED``.

        Raises:
            MeasurementSetupError: Before creating the folder: the reservation
                failed, the plan has errors, the raw signal is not saved
                without ``confirm_no_raw``, or the folder cannot be created.
            KeyboardInterrupt: After closing the manifest as ``cancelled``.

        """
        cancel = cancel if cancel is not None else threading.Event()
        stop = stop if stop is not None else threading.Event()
        save = config.save
        if not save.raw and (save.peaks or save.spectra) and not confirm_no_raw:
            msg = (
                "Sin señal cruda no se podrá reprocesar: hay que confirmarlo "
                "(confirm_no_raw=True)"
            )
            raise MeasurementSetupError(msg)
        _notify(self._listener, "on_phase", MeasurementPhase.RESERVING)
        try:
            reservation = self._spectrometer.reserve(
                OWNER,
                preemptible=False,
                lock_settings=True,
                timeout_s=self._reserve_timeout_s,
            )
        except SpectrometerError as error:
            msg = f"No se pudo reservar el espectrómetro: {error}"
            raise MeasurementSetupError(msg) from error
        if cancel.is_set():
            reservation.release()
            logger.info("Medición cancelada antes de empezar")
            stamp = _now().isoformat()
            return MeasurementSummary(
                folder=None,
                status=RunStatus.CANCELLED,
                takes=(),
                started_at=stamp,
                finished_at=stamp,
                duration_s=0.0,
                bytes_written=0,
                estimate=None,
                warnings=(),
            )
        try:
            execution = self._prepare(reservation, config, processor, background)
        except BaseException:
            reservation.release()
            raise
        return execution.execute(cancel, stop)

    def _prepare(
        self,
        reservation: SpectrometerReservation,
        config: MeasurementConfig,
        processor: Processor | None,
        background: BackgroundReference | None,
    ) -> "_Execution":
        info, settings_before = reservation.info, reservation.settings
        if info is None or settings_before is None:
            msg = "El espectrómetro no está conectado"
            raise MeasurementSetupError(msg)
        plan = plan_measurement(
            config,
            PlanContext(
                info=info,
                current_settings=settings_before,
                max_read_lines=reservation.max_read_lines,
                processor=processor,
                background=background,
                free_disk_bytes=_free_disk_bytes(self._data_root),
                cost=self._cost,
                data_root=self._data_root,
            ),
        )
        _notify(self._listener, "on_plan", plan)
        if not plan.ok:
            details = "; ".join(str(issue) for issue in plan.errors)
            msg = f"El plan tiene errores: {details}"
            raise MeasurementSetupError(msg, plan.errors)
        store = (
            self._store_arg
            if self._store_arg is not None
            else Hdf5Store(self._data_root)
        )
        started_at = _now()
        pc_start = self._clock.now()
        try:
            folder = store.create(config.name, started_at)
        except StorageError as error:
            msg = f"No se pudo crear la carpeta de la medición: {error}"
            raise MeasurementSetupError(msg) from error
        return _Execution(
            runner=self,
            reservation=reservation,
            plan=plan,
            info=info,
            settings_before=settings_before,
            processor=processor,
            background=background
            if background is not None
            else (processor.background if processor is not None else None),
            store=store,
            folder=folder,
            started_at=started_at,
            pc_start=pc_start,
        )


def _notify(listener: object | None, method: str, *args: object) -> None:
    callback = getattr(listener, method, None)
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:
        logger.exception("El listener falló en %s", method)


class _Execution:
    """State of one run, from the folder creation to the summary."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        runner: MeasurementRunner,
        reservation: SpectrometerReservation,
        plan: MeasurementPlan,
        info: SpectrometerInfo,
        settings_before: SensorSettings,
        processor: Processor | None,
        background: BackgroundReference | None,
        store: MeasurementStore,
        folder: Path,
        started_at: datetime,
        pc_start: float,
    ) -> None:
        self.listener = runner._listener
        self.clock = runner._clock
        self.reservation = reservation
        self.plan = plan
        self.config = plan.config
        self.info = info
        self.settings_before = settings_before
        self.processor = processor
        self.session_background = background
        self.store = store
        self.folder = folder
        self.started_at = started_at
        self.pc_start = pc_start
        self.measurement_id = str(uuid.uuid4())
        self.results: list[TakeResult] = []
        self.warnings: list[str] = []
        self.backgrounds: dict[int, BackgroundEntry] = {}
        self.processors: dict[int | None, Processor] = {}
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.last_progress = -math.inf
        self.current_take: Take | None = None
        self.log_handler: logging.Handler | None = None
        self.saved_level: int | None = None
        self.manifest = self._initial_manifest()

    # -- notifications ---------------------------------------------------------

    def warn(self, message: str) -> None:
        logger.warning("%s", message)
        self.warnings.append(message)
        _notify(self.listener, "on_warning", message)

    def ask(self, message: str) -> bool:
        callback = getattr(self.listener, "ask", None)
        if callback is None:
            logger.info("%s (sin listener: se continúa)", message)
            return not self.cancel.is_set()
        answer = bool(callback(message))
        return answer and not self.cancel.is_set()

    def elapsed_s(self) -> float:
        return self.clock.now() - self.pc_start

    def progress(  # noqa: PLR0913
        self,
        phase: MeasurementPhase,
        *,
        settings: SensorSettings | None = None,
        lines_read: int = 0,
        n_lines: int = 0,
        attempt: int = 1,
        force: bool = False,
    ) -> None:
        now = time.monotonic()
        if not force and now - self.last_progress < PROGRESS_INTERVAL_S:
            return
        self.last_progress = now
        take = self.current_take
        durations = self.plan.estimate.take_duration_s
        remaining = 0.0
        if take is not None and durations:
            fraction = lines_read / n_lines if n_lines else 0.0
            remaining = sum(durations[take.index + 1 :]) + durations[take.index] * (
                1 - fraction
            )
        elif durations:
            remaining = sum(durations)
        _notify(
            self.listener,
            "on_progress",
            MeasurementProgress(
                phase=phase,
                take_index=take.index if take is not None else None,
                n_takes=len(self.plan.takes),
                settings=settings,
                lines_read=lines_read,
                n_lines=n_lines,
                attempt=attempt,
                elapsed_s=self.elapsed_s(),
                remaining_s=remaining,
                bytes_written=self.store.bytes_written,
                folder=self.folder,
            ),
        )

    # -- manifest ----------------------------------------------------------------

    def _effective_processing_config(self) -> dict[str, Any] | None:
        if self.processor is None:
            return None
        mode = self.plan.effective_background_mode
        config = dataclasses.replace(self.processor.config, background_mode=mode)
        return config.to_dict()

    def _initial_manifest(self) -> dict[str, Any]:
        config = self.config
        resolved = self.plan.resolved
        applied = self.processor is not None and (
            config.save.peaks or config.save.spectra
        )
        return {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "measurement_id": self.measurement_id,
            "name": config.name,
            "description": config.description,
            "operator": config.operator,
            "status": "running",
            "started_at": self.started_at.isoformat(),
            "perf_counter_at_start_s": self.pc_start,
            "finished_at": None,
            "perf_counter_at_end_s": None,
            "clock_offset_change_s": None,
            "software": software_info(),
            "spectrometer": spectrometer_info(self.info),
            "settings_before": dataclasses.asdict(self.settings_before),
            "processing": {
                "applied": applied,
                "timing": config.processing_timing,
                "config": self._effective_processing_config(),
                "resolved": resolved.to_dict() if resolved is not None else None,
                "processing_version": PROCESSING_VERSION,
            },
            "backgrounds": [],
            "config": config.to_dict(),
            "plan": self.plan.to_dict(),
            "takes": [],
            "warnings": [],
            "summary": None,
        }

    def write_manifest(self) -> None:
        self.manifest["warnings"] = list(self.warnings)
        try:
            self.store.write_manifest(self.manifest)
        except StorageError as error:
            self.warn(
                f"No se pudo actualizar measurement.json ({error}); "
                "se reintenta en la toma siguiente"
            )

    def record(self, take: Take, result: TakeResult) -> None:
        self.results.append(result)
        settings = take.point.settings
        self.manifest["takes"].append(
            {
                "index": take.index,
                "point": take.point.index,
                "repetition": take.repetition,
                "file": result.file,
                "status": result.status.value,
                "line_time_us": settings.line_time_us if settings else None,
                "integration_time_us": settings.integration_time_us
                if settings
                else None,
                "n_lines": take.point.n_lines,
                "lost_lines": result.lost_lines,
                "rate_ok": result.rate_ok,
                "error": result.error,
            }
        )
        _notify(self.listener, "on_take", result)
        self.write_manifest()

    # -- execution -----------------------------------------------------------------

    def execute(
        self, cancel: threading.Event, stop: threading.Event
    ) -> MeasurementSummary:
        self.cancel, self.stop = cancel, stop
        self._attach_log()
        logger.info(
            "Medición %s (%s): %d tomas en %s",
            self.config.name,
            self.measurement_id,
            len(self.plan.takes),
            self.folder,
        )
        for issue in self.plan.warnings:
            logger.info("Aviso del plan %s", issue)
        self.write_manifest()
        error: str | None = None
        try:
            status, error = self._run_all()
        except KeyboardInterrupt:
            self._finish(RunStatus.CANCELLED, "Interrumpido con Ctrl+C")
            raise
        except Exception as unexpected:
            logger.exception("Error inesperado en la medición")
            status, error = RunStatus.FAILED, f"Error inesperado: {unexpected}"
        return self._finish(status, error)

    # One return per exception: the table of A4, kept flat on purpose.
    def _run_all(self) -> tuple[RunStatus, str | None]:  # noqa: C901, PLR0911
        try:
            self._backgrounds()
        except _CancelledError:
            return RunStatus.CANCELLED, None
        except _RetriesExhaustedError as error:
            return RunStatus.ABORTED, f"No se pudo capturar el fondo: {error}"
        except _AbortError as error:
            return error.status, str(error)
        except SpectrometerError as error:
            return RunStatus.ABORTED, f"Error del espectrómetro en el fondo: {error}"
        except StorageError as error:
            return RunStatus.FAILED, str(error)
        except ProcessingError as error:
            return RunStatus.ABORTED, f"No se pudo preparar el procesamiento: {error}"
        _notify(self.listener, "on_phase", MeasurementPhase.RUNNING)
        for take in self.plan.takes:
            if self.cancel.is_set():
                return RunStatus.CANCELLED, None
            if self.stop.is_set():
                return RunStatus.STOPPED, None
            outcome = self._run_take(take)
            if outcome is not None:
                return outcome
        return RunStatus.COMPLETED, None

    def _run_take(self, take: Take) -> tuple[RunStatus, str | None] | None:  # noqa: PLR0911
        self.current_take = take
        started = self.clock.now()
        try:
            result = self._take(take, started)
        except _CancelledError:
            logger.info("Toma %d cancelada: no se guarda", take.index)
            return RunStatus.CANCELLED, None
        except _RetriesExhaustedError as error:
            message = str(error)
            self.record(
                take,
                TakeResult(
                    take.index,
                    TakeStatus.SKIPPED,
                    error.attempts,
                    error=message,
                    duration_s=self.clock.now() - started,
                ),
            )
            if self.config.errors.after_retries == "abort":
                return RunStatus.ABORTED, f"Toma {take.index}: {message}"
            return None
        except _AbortError as error:
            self._record_failed(take, str(error), started)
            return error.status, f"Toma {take.index}: {error}"
        except SpectrometerError as error:
            message = f"{type(error).__name__}: {error}"
            self._record_failed(take, message, started)
            return RunStatus.ABORTED, f"Toma {take.index}: {message}"
        except (StorageError, OSError) as error:
            self._record_failed(take, str(error), started)
            return RunStatus.FAILED, f"Toma {take.index}: {error}"
        self.record(take, result)
        return None

    def _record_failed(self, take: Take, message: str, started: float) -> None:
        logger.error("Toma %d fallida: %s", take.index, message)
        self.record(
            take,
            TakeResult(
                take.index,
                TakeStatus.FAILED,
                1,
                error=message,
                duration_s=self.clock.now() - started,
            ),
        )

    # -- waiting, applying and reading ----------------------------------------------

    def wait(self, seconds: float) -> None:
        """Wait on the runner clock, checking ``cancel`` every 0.1 s."""
        deadline = self.clock.now() + seconds
        while (remaining := deadline - self.clock.now()) > 0:
            if self.cancel.is_set():
                raise _CancelledError
            self.clock.sleep(min(WAIT_STEP_S, remaining))
        if self.cancel.is_set():
            raise _CancelledError

    def _attempt(
        self,
        settings: SensorSettings,
        n_lines: int,
        attempt: int,
        phase: MeasurementPhase,
    ) -> _Read:
        reservation = self.reservation
        if reservation.settings != settings:
            applied = reservation.apply_settings(settings)
            if applied != settings:
                msg = f"Se aplicaron {applied} en lugar de {settings}"
                raise _AbortError(msg)
            if self.config.settle_s > 0:
                self.wait(self.config.settle_s)
        obs_t: list[float] = []
        obs_lines: list[int] = []

        def on_lines(lines_read: int) -> None:
            obs_t.append(self.clock.now())
            obs_lines.append(lines_read)
            self.progress(
                phase,
                settings=settings,
                lines_read=lines_read,
                n_lines=n_lines,
                attempt=attempt,
            )

        self.progress(
            phase, settings=settings, n_lines=n_lines, attempt=attempt, force=True
        )
        read_started = self.clock.now()
        frame = reservation.read_lines(
            n_lines,
            cancel=self.cancel,
            progress=on_lines,
            allow_loss=self.config.errors.accept_lost_lines,
        )
        read_finished = self.clock.now()
        if frame.settings != settings:
            msg = f"La lectura usó {frame.settings} en lugar de {settings}"
            raise _AbortError(msg)
        return _Read(frame, obs_t, obs_lines, read_started, read_finished, attempt)

    def read(
        self, settings: SensorSettings, n_lines: int, phase: MeasurementPhase
    ) -> _Read:
        """Apply and read with the retry policy of A4."""
        policy = self.config.errors
        attempts = policy.retries + 1
        last: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return self._attempt(settings, n_lines, attempt, phase)
            except ReadCancelledError as error:
                raise _CancelledError from error
            except (ReadTimeoutError, LinesLostError, CommandRejectedError) as error:
                last = error
                self.warn(
                    f"Intento {attempt} de {attempts} fallido "
                    f"({type(error).__name__}: {error})"
                )
                if attempt < attempts:
                    self.wait(policy.retry_delay_s)
        message = f"{type(last).__name__}: {last} tras {attempts} intento(s)"
        raise _RetriesExhaustedError(message, attempts)

    # -- backgrounds (A6) ------------------------------------------------------------

    def _backgrounds(self) -> None:
        plan, options = self.plan, self.config.background
        origins = plan.background_origins
        if options.capture and origins:
            to_capture = [k for k, origin in enumerate(origins) if origin == "captured"]
            if to_capture:
                _notify(self.listener, "on_phase", MeasurementPhase.BACKGROUND)
                approx_s = sum(
                    plan.distinct_settings[k].read_duration_s(
                        plan.background_lines[k], plan.lines_per_frame
                    )
                    for k in to_capture
                )
                if not self.ask(
                    "Tapa el brazo de muestra y presiona Continuar. Se capturarán "
                    f"{len(to_capture)} fondo(s) (≈ {approx_s:.1f} s)."
                ):
                    raise _CancelledError
            for key, settings in enumerate(plan.distinct_settings):
                if origins[key] == "session" and self.session_background is not None:
                    self.backgrounds[key] = BackgroundEntry(
                        key, self.session_background, "session"
                    )
                    continue
                self.backgrounds[key] = self._capture(key, settings)
            if to_capture and not self.ask(
                "Destapa el brazo de muestra y presiona Continuar."
            ):
                raise _CancelledError
        elif origins and self.session_background is not None:
            self.backgrounds[0] = BackgroundEntry(0, self.session_background, "session")
        if self.backgrounds:
            self._save_backgrounds()
        self._build_processors()

    def _capture(self, key: int, settings: SensorSettings) -> BackgroundEntry:
        n_ref = self.plan.background_lines[key]
        logger.info(
            "Capturando el fondo b%02d con %s (%d líneas)", key, settings, n_ref
        )
        read = self.read(settings, n_ref, MeasurementPhase.BACKGROUND)
        frame = read.frame
        reference = BackgroundReference.from_lines(
            frame.lines,
            settings=frame.settings,
            camera_id=self.info.camera_id,
            n_pixels=self.info.n_pixels,
        )
        lines = frame.lines if self.config.background.save_lines else None
        return BackgroundEntry(key, reference, "captured", lines)

    def _save_backgrounds(self) -> None:
        entries = [self.backgrounds[k] for k in sorted(self.backgrounds)]
        file = self.store.write_backgrounds(
            entries,
            {"format_version": FORMAT_VERSION, "measurement_id": self.measurement_id},
        )
        self.manifest["backgrounds"] = [
            {
                "key": e.key,
                "origin": e.origin,
                "settings": dataclasses.asdict(e.reference.settings),
                "n_lines": e.reference.n_lines,
                "camera_id": e.reference.camera_id,
                "captured_at": e.reference.captured_at,
                "file": file,
                "dataset": f"/{background_group(e.key)}",
            }
            for e in entries
        ]
        self.write_manifest()

    def _build_processors(self) -> None:
        processor = self.processor
        if processor is None:
            return
        if self.plan.effective_background_mode == "reference" and self.backgrounds:
            config = dataclasses.replace(processor.config, background_mode="reference")
            for key, entry in self.backgrounds.items():
                self.processors[key] = Processor(
                    processor.axis.wavelength_nm, config, entry.reference
                )
        else:
            self.processors[None] = processor

    # -- takes -------------------------------------------------------------------

    def _take(self, take: Take, started: float) -> TakeResult:
        point = take.point
        settings = point.settings
        if settings is None:  # the plan was ok, so this cannot happen
            msg = f"El punto {point.index} no tiene parámetros válidos"
            raise _AbortError(msg, RunStatus.FAILED)
        read = self.read(settings, point.n_lines, MeasurementPhase.RUNNING)
        frame = read.frame
        rate = check_rate(
            read.obs_t_s,
            read.obs_lines,
            settings.line_time_us,
            self.config.rate_tolerance,
        )
        if not rate.rate_ok:
            self.warn(
                f"Toma {take.index}: ritmo fuera de tolerancia "
                f"({rate.observed_line_time_us:.2f} µs observados contra "
                f"{settings.line_time_us} µs nominales)"
            )
        key = point.background_key
        processor = self.processors.get(key if key in self.processors else None)
        reference = self.backgrounds[key].reference if key in self.backgrounds else None
        stale = reference is not None and not reference.matches(frame.settings)
        save = self.config.save
        writer = self.store.open_take(
            take.index,
            chunk_lines=self.plan.lines_per_frame,
            compression=save.compression,
            gzip_level=save.gzip_level,
        )
        try:
            if save.raw:
                writer.write("raw", np.asarray(frame.lines), compress=True)
            writer.write("line_times_s", frame.line_times_s - self.pc_start)
            writer.write(
                "rate_obs_t_s",
                np.asarray(read.obs_t_s, dtype=np.float64) - self.pc_start,
            )
            writer.write("rate_obs_lines", np.asarray(read.obs_lines, dtype=np.int64))
            processing_status, processing_error, edge = self._process(
                writer, processor, frame
            )
            if processing_status == "failed" and not save.raw:
                msg = f"Falló el procesamiento y no hay señal cruda: {processing_error}"
                raise _RetriesExhaustedError(msg, read.attempts)  # noqa: TRY301
            if processing_status == "failed":
                status = TakeStatus.PROCESSING_FAILED
            elif frame.lost_lines > 0:
                status = TakeStatus.OK_WITH_LOSS
            else:
                status = TakeStatus.OK
            writer.set_attrs(
                self._take_attrs(
                    take,
                    read,
                    rate,
                    status,
                    processing_status,
                    processing_error,
                    edge,
                    stale,
                )
            )
            file = writer.commit()
        except BaseException:
            writer.discard()
            raise
        result = TakeResult(
            index=take.index,
            status=status,
            attempts=read.attempts,
            error=processing_error or None,
            file=file,
            lost_lines=frame.lost_lines,
            observed_line_time_us=rate.observed_line_time_us,
            rate_ok=rate.rate_ok,
            edge_peak_fraction=edge,
            background_stale=stale,
            duration_s=self.clock.now() - started,
        )
        self.progress(
            MeasurementPhase.RUNNING,
            settings=settings,
            lines_read=frame.n_lines,
            n_lines=frame.n_lines,
            attempt=read.attempts,
            force=True,
        )
        return result

    def _process(
        self, writer: TakeWriter, processor: Processor | None, frame: Frame
    ) -> tuple[str, str, float]:
        """Process after the take (A5); returns ``(status, error, edge fraction)``."""
        save = self.config.save
        if processor is None or not (save.peaks or save.spectra):
            return "none", "", math.nan
        lines = frame.lines
        n = frame.n_lines
        try:
            if save.spectra:
                peaks = self._spectra_by_portions(writer, processor, lines)
            else:
                peaks = processor.peaks_from_lines(lines)
            if save.peaks:
                writer.write("peak_opd_nm", np.asarray(peaks.opd_nm, dtype=np.float64))
                writer.write(
                    "peak_amplitude", np.asarray(peaks.amplitude, dtype=np.float64)
                )
                writer.write("peak_index", np.asarray(peaks.index, dtype=np.int32))
        except (ProcessingError, MemoryError) as error:
            logger.exception("Falló el procesamiento de la toma")
            for name in ("spectra", "peak_opd_nm", "peak_amplitude", "peak_index"):
                _delete(writer, name)
            return "failed", f"{type(error).__name__}: {error}", math.nan
        edge_bins = (peaks.index == 0) | (peaks.index == processor.length_opd - 1)
        edge = float(np.count_nonzero(edge_bins)) / n if n else math.nan
        return "ok", "", edge

    def _spectra_by_portions(
        self, writer: TakeWriter, processor: Processor, lines: np.ndarray
    ) -> "_PeaksArrays":
        n = lines.shape[0]
        dtype = self.config.save.spectra_dtype
        writer.create("spectra", (n, processor.length_opd), dtype, compress=True)
        starts = list(range(0, n, PROCESSING_PORTION_LINES))
        if len(starts) > 1 and n - starts[-1] < FRAME_MEAN_LINES:
            starts.pop()  # keep the last frame_mean window with its lines
        bounds = list(zip(starts, [*starts[1:], n], strict=True))
        opd = np.empty(n, dtype=np.float64)
        amplitude = np.empty(n, dtype=np.float64)
        index = np.empty(n, dtype=np.intp)
        for start, stop in bounds:
            spectra = processor.spectra(lines[start:stop])
            found = processor.peaks(spectra)
            writer.write_rows("spectra", start, spectra.astype(dtype, copy=False))
            opd[start:stop] = found.opd_nm
            amplitude[start:stop] = found.amplitude
            index[start:stop] = found.index
        return _PeaksArrays(opd, amplitude, index)

    def _take_attrs(  # noqa: PLR0913
        self,
        take: Take,
        read: _Read,
        rate: RateCheck,
        status: TakeStatus,
        processing_status: str,
        processing_error: str,
        edge: float,
        stale: bool,
    ) -> dict[str, Any]:
        point = take.point
        applied = read.frame.settings
        key = point.background_key
        return {
            "format_version": FORMAT_VERSION,
            "measurement_id": self.measurement_id,
            "take_index": take.index,
            "point_index": point.index,
            "repetition": take.repetition,
            "frequency_hz": _nan(point.frequency_hz),
            "lines_per_period_requested": _nan(point.lines_per_period_requested),
            "lines_per_period": _nan(point.lines_per_period),
            "line_time_us_requested": float(point.line_time_us_requested),
            "line_time_us": applied.line_time_us,
            "integration_time_us": applied.integration_time_us,
            "gain": applied.gain,
            "offset": applied.offset,
            "bit_depth": applied.bit_depth,
            "line_rate_hz": applied.line_rate_hz,
            "n_lines_requested": point.n_lines_requested,
            "n_lines": read.frame.n_lines,
            "lost_lines": read.frame.lost_lines,
            "attempts": read.attempts,
            "read_started_s": read.read_started_s - self.pc_start,
            "read_finished_s": read.read_finished_s - self.pc_start,
            "observed_line_time_us": rate.observed_line_time_us,
            "rate_ok": rate.rate_ok,
            "status": status.value,
            "processing_status": processing_status,
            "processing_error": processing_error,
            "background_key": key
            if key is not None and key in self.backgrounds
            else -1,
            "background_stale": stale,
            "edge_peak_fraction": edge,
        }

    # -- end -----------------------------------------------------------------------

    def _attach_log(self) -> None:
        try:
            handler = self.store.log_handler()
        except StorageError as error:
            self.warn(f"No se pudo abrir measurement.log: {error}")
            return
        if handler is None:
            return
        hfoct_logger = logging.getLogger(HFOCT_LOGGER)
        if hfoct_logger.getEffectiveLevel() > logging.INFO:
            self.saved_level = hfoct_logger.level
            hfoct_logger.setLevel(logging.INFO)
        hfoct_logger.addHandler(handler)
        self.log_handler = handler

    def _detach_log(self) -> None:
        handler, self.log_handler = self.log_handler, None
        if handler is None:
            return
        hfoct_logger = logging.getLogger(HFOCT_LOGGER)
        hfoct_logger.removeHandler(handler)
        handler.close()
        if self.saved_level is not None:
            hfoct_logger.setLevel(self.saved_level)
            self.saved_level = None

    def _restore_and_release(self) -> SensorSettings | None:
        reservation = self.reservation
        try:
            if (
                self.config.restore_settings
                and reservation.active
                and reservation.settings != self.settings_before
            ):
                reservation.apply_settings(self.settings_before)
                logger.info("Parámetros restaurados: %s", self.settings_before)
        except SpectrometerError as error:
            self.warn(f"No se pudieron restaurar los parámetros previos: {error}")
        final = reservation.settings
        try:
            reservation.release()
        except SpectrometerError as error:
            self.warn(f"No se pudo liberar el espectrómetro: {error}")
        return final

    def _finish(self, status: RunStatus, error: str | None) -> MeasurementSummary:
        _notify(self.listener, "on_phase", MeasurementPhase.FINALIZING)
        self.current_take = None
        final_settings = self._restore_and_release()
        finished_at = _now()
        pc_end = self.clock.now()
        duration = pc_end - self.pc_start
        offset_change = (finished_at - self.started_at).total_seconds() - duration
        if (
            isinstance(self.clock, SystemClock)
            and abs(offset_change) > CLOCK_JUMP_WARNING_S
        ):
            self.warn(
                f"El reloj del sistema saltó {offset_change:+.1f} s durante la "
                "medición; los instantes relativos no cambian"
            )
        if error:
            logger.error("La medición terminó con %s: %s", status.value, error)
        summary = MeasurementSummary(
            folder=self.folder,
            status=status,
            takes=tuple(self.results),
            started_at=self.started_at.isoformat(),
            finished_at=finished_at.isoformat(),
            duration_s=duration,
            bytes_written=0,
            estimate=self.plan.estimate,
            warnings=tuple(self.warnings),
            error=error,
            backgrounds=tuple(
                self.backgrounds[k].reference for k in sorted(self.backgrounds)
            ),
            session_background=next(
                (
                    e.reference
                    for e in self.backgrounds.values()
                    if e.origin == "captured"
                    and final_settings is not None
                    and e.reference.matches(final_settings)
                ),
                None,
            ),
        )
        self.manifest.update(
            status=status.value,
            finished_at=finished_at.isoformat(),
            perf_counter_at_end_s=pc_end,
            clock_offset_change_s=offset_change,
            error=error,
            summary={
                "n_ok": summary.n_ok,
                "n_skipped": summary.n_skipped,
                "lost_lines_total": summary.lost_lines_total,
                "rate_warnings": summary.rate_warnings,
                "bytes_written": self.store.bytes_written,
                "duration_s": duration,
            },
        )
        self.write_manifest()
        logger.info(
            "Medición %s: %s, %d de %d tomas guardadas, %.1f s (estimado %.1f s), "
            "%d B escritos (estimado %d B)",
            self.config.name,
            status.value,
            summary.n_ok,
            len(self.plan.takes),
            duration,
            self.plan.estimate.duration_s,
            self.store.bytes_written,
            self.plan.estimate.bytes_total,
        )
        self._detach_log()
        return dataclasses.replace(summary, bytes_written=self.store.bytes_written)


@dataclass(frozen=True)
class _PeaksArrays:
    opd_nm: np.ndarray
    amplitude: np.ndarray
    index: np.ndarray


def _nan(value: float | None) -> float:
    return math.nan if value is None else float(value)


def _delete(writer: TakeWriter, name: str) -> None:
    delete = getattr(writer, "delete", None)
    if delete is not None:
        delete(name)

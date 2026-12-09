"""The plan of a measurement: expansion (A1), validation (A2) and estimates (A3).

:func:`plan_measurement` is pure: it does not touch the hardware and runs in
O(takes), so the view can call it on every edit. ``MeasurementRunner`` calls
it again with the values of the reserved device before creating the folder.
"""

import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Self

from hfoct.acquisition.config import (
    ExplicitLineTimes,
    FixedDuration,
    FixedIntegration,
    FixedLines,
    FixedPeriods,
    FractionOfLineTime,
    FrequencyGrid,
    IntegrationRule,
    LengthRule,
    LineTimeMinus,
    MeasurementConfig,
)
from hfoct.acquisition.errors import PlanIssue
from hfoct.processing import BackgroundReference, Processor, ResolvedConfig
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    InvalidSettingsError,
    SensorSettings,
    SpectrometerInfo,
)
from hfoct.spectrometer.settings import LINE_TIME_RANGE_US, N_PIXELS, US_PER_S

DEFAULT_LINES_PER_FRAME = 100
"""``L`` assumed without a device (Cobra + PCIe-1433)."""
DEFAULT_MAX_READ_LINES = 524_288
"""``max_read_lines`` assumed without a device: 2 GiB of 2048 ``uint16`` pixels."""
BYTES_PER_COUNT = 2
FILE_OVERHEAD_BYTES = 16_000
"""HDF5 overhead per file (assumption of A3, to check with h5py)."""
MANIFEST_BASE_BYTES = 50_000
MANIFEST_TAKE_BYTES = 600
PEAK_BYTES_PER_LINE = 20
"""``peak_opd_nm`` (8) + ``peak_amplitude`` (8) + ``peak_index`` (4)."""
TIME_BYTES_PER_LINE = 8
RATE_OBS_BYTES_PER_BLOCK = 16
BACKGROUND_COUNTS_BYTES_PER_PIXEL = 8
SPECTRA_ITEMSIZE = {"float32": 4, "float64": 8}
MIN_LINES_PER_PERIOD = 2.0
LONG_MEASUREMENT_S = 3600.0
DISK_ERROR_FACTOR = 1.1
DISK_WARNING_FACTOR = 2.0
SPECTRA_WARNING_FACTOR = 4.0
LINES_PER_PROCESSING_UNIT = 100
MB = 1_000_000
MS_PER_S = 1000.0
# Tolerance of the float expressions rounded to integers (A1): 1e6/(f·lpp)
# may give 49.99999999 for 50.
_ROUND_EPSILON = 1e-9
_ONEDRIVE_VARIABLES = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")


def ceil_div(a: int, b: int) -> int:
    """Return ``ceil(a / b)`` for integers, exactly.

    Args:
        a: Dividend, at least 0.
        b: Divisor, at least 1.

    Returns:
        The ceiling of the quotient.

    """
    return -(-a // b)


@dataclass(frozen=True)
class CostModel:
    """Coefficients of the duration and size estimates (A3).

    Every value is an adjustable preference; the defaults are assumptions or
    laptop measurements until the lab visits.

    Attributes:
        apply_s: Applying new settings, in s.
        stream_start_s: Fixed delay of each ``read_lines``, in s.
        proc_ms_per_100: ``(a, b)`` of the median processing time of 100
            lines, ``a + b · length_opd`` ms.
        proc_p95_ms_per_100: The same for the 95th percentile.
        write_mb_s: Disk write rate, in MB/s.
        gzip_mb_s: gzip-1 + shuffle compression rate, in MB/s.
        gzip_ratio_raw: Compressed size over raw size.

    """

    apply_s: float = 0.1
    stream_start_s: float = 0.015
    proc_ms_per_100: tuple[float, float] = (23.9, 0.00834)
    proc_p95_ms_per_100: tuple[float, float] = (42.1, 0.00972)
    write_mb_s: float = 200.0
    gzip_mb_s: float = 175.0
    gzip_ratio_raw: float = 0.53

    def __post_init__(self) -> None:
        """Convert the pairs to tuples of float and check the rates.

        Raises:
            ValueError: If a value is negative, a rate is not positive, or a
                pair does not have two values.

        """
        for name in ("proc_ms_per_100", "proc_p95_ms_per_100"):
            pair = tuple(float(v) for v in getattr(self, name))
            if len(pair) != 2 or min(pair) < 0:  # noqa: PLR2004
                msg = f"{name} debe ser un par (a, b) de números ≥ 0"
                raise ValueError(msg)
            object.__setattr__(self, name, pair)
        for name in ("apply_s", "stream_start_s", "gzip_ratio_raw"):
            if not float(getattr(self, name)) >= 0:
                msg = f"{name} debe ser ≥ 0"
                raise ValueError(msg)
        for name in ("write_mb_s", "gzip_mb_s"):
            if not float(getattr(self, name)) > 0:
                msg = f"{name} debe ser > 0"
                raise ValueError(msg)

    def processing_s(self, n_lines: int, length_opd: int) -> float:
        """Return the median time to process ``n_lines`` lines.

        Args:
            n_lines: Lines to process.
            length_opd: Bins of the transform.

        Returns:
            ``(n / 100) · (a + b · length_opd)`` ms, in s.

        """
        a, b = self.proc_ms_per_100
        return n_lines / LINES_PER_PROCESSING_UNIT * (a + b * length_opd) / MS_PER_S

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary.

        Returns:
            One key per field; pairs as lists.

        """
        return {
            f.name: list(v) if isinstance(v := getattr(self, f.name), tuple) else v
            for f in fields(self)
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build a cost model from :meth:`to_dict` output.

        Args:
            data: Mapping with some or all of the fields.

        Returns:
            The cost model.

        Raises:
            ValueError: If ``data`` has unknown keys or invalid values.

        """
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            msg = f"CostModel: claves desconocidas {unknown}"
            raise ValueError(msg)
        try:
            return cls(**data)
        except TypeError as error:
            msg = f"CostModel inválido: {error}"
            raise ValueError(msg) from error


@dataclass(frozen=True, eq=False)
class PlanContext:
    """What the plan needs to know about the device and the session.

    Attributes:
        info: Connected spectrometer; ``None`` makes the plan provisional,
            with ``L`` = 100 and ``P`` = 2048.
        current_settings: Settings in force; ``gain`` and ``offset`` come from
            them when the configuration leaves them as ``None``.
        max_read_lines: Largest ``read_lines()``; by default
            ``info.max_read_lines``.
        processor: ``Processor`` of the session; without it no peaks or
            transform can be saved.
        background: Background of the session.
        free_disk_bytes: Free space where the data go, if known.
        cost: Coefficients of the estimates.
        data_root: Folder of the measurements, to warn about OneDrive.

    """

    info: SpectrometerInfo | None = None
    current_settings: SensorSettings | None = None
    max_read_lines: int | None = None
    processor: Processor | None = None
    background: BackgroundReference | None = None
    free_disk_bytes: int | None = None
    cost: CostModel = field(default_factory=CostModel)
    data_root: Path | None = None


@dataclass(frozen=True)
class SweepPoint:
    """One point of the sweep, with the requested and applied values.

    Attributes:
        index: Position in the sweep.
        frequency_hz: Frequency, or ``None`` with an explicit list.
        lines_per_period_requested: Requested ``lpp``, or ``None`` with a list.
        line_time_us_requested: Requested ``ltm``, before rounding.
        line_time_us: ``ltm`` after rounding, even if out of range.
        integration_time_us: ``int`` given by the rule.
        settings: Applied settings, or ``None`` if the point is invalid
            (V1, V4).
        lines_per_period: Effective ``lpp`` = ``1e6 / (f · ltm)``, or ``None``.
        n_lines_requested: Lines given by the length rule.
        n_lines: Lines read: ``n_lines_requested`` rounded up to whole blocks.
        background_key: Key of the background of the point, or ``None``.

    """

    index: int
    frequency_hz: float | None
    lines_per_period_requested: float | None
    line_time_us_requested: float
    line_time_us: int
    integration_time_us: int
    settings: SensorSettings | None
    lines_per_period: float | None
    n_lines_requested: int
    n_lines: int
    background_key: int | None


@dataclass(frozen=True)
class Take:
    """One take of the plan, in execution order.

    Attributes:
        index: Execution order, from 0.
        point: Sweep point.
        repetition: Repetition of the point, from 0.

    """

    index: int
    point: SweepPoint
    repetition: int


@dataclass(frozen=True)
class Estimate:
    """Estimated duration and size of a measurement (A3).

    Attributes:
        duration_s: Total, without the time the user takes to cover the arm.
        read_s: Reading the takes.
        background_s: Capturing the backgrounds.
        overhead_s: Applying settings, settling and starting the streams.
        processing_s: Processing after each take.
        write_s: Writing and compressing.
        bytes_total: Total size on disk.
        bytes_by_kind: ``raw``, ``spectra``, ``peaks``, ``times``,
            ``background`` and ``overhead``, in bytes.
        take_duration_s: Estimated duration of each take, in order.

    """

    duration_s: float
    read_s: float
    background_s: float
    overhead_s: float
    processing_s: float
    write_s: float
    bytes_total: int
    bytes_by_kind: Mapping[str, int]
    take_duration_s: tuple[float, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary.

        Returns:
            The fields, without the per-take durations.

        """
        return {
            "duration_s": self.duration_s,
            "read_s": self.read_s,
            "background_s": self.background_s,
            "overhead_s": self.overhead_s,
            "processing_s": self.processing_s,
            "write_s": self.write_s,
            "bytes_total": self.bytes_total,
            "bytes_by_kind": dict(self.bytes_by_kind),
        }


@dataclass(frozen=True, eq=False)
class MeasurementPlan:
    """Validated expansion of a configuration against a device (A1).

    Attributes:
        config: The configuration.
        points: Sweep points, in sweep order.
        takes: Takes, in execution order.
        distinct_settings: Distinct applied settings, in order of first use;
            the background keys index it.
        background_origins: Per key, ``"captured"`` or ``"session"`` (copied
            from the session); empty without backgrounds by key.
        background_lines: Per key, lines of the capture (``n_ref``).
        resolved: Processing band, or ``None`` without processor.
        effective_background_mode: ``"reference"``, ``"frame_mean"``,
            ``"none"``, or ``None`` without processor and without capture.
        issues: Errors and warnings.
        estimate: Duration and size.
        provisional: Planned without a device (V19).
        lines_per_frame: ``L`` used.
        n_pixels: ``P`` used.
        max_read_lines: Largest ``read_lines()`` used for V6.

    """

    config: MeasurementConfig
    points: tuple[SweepPoint, ...]
    takes: tuple[Take, ...]
    distinct_settings: tuple[SensorSettings, ...]
    background_origins: tuple[str, ...]
    background_lines: tuple[int, ...]
    resolved: ResolvedConfig | None
    effective_background_mode: str | None
    issues: tuple[PlanIssue, ...]
    estimate: Estimate
    provisional: bool
    lines_per_frame: int
    n_pixels: int
    max_read_lines: int

    @property
    def ok(self) -> bool:
        """Whether the plan has no errors."""
        return not self.errors

    @property
    def errors(self) -> tuple[PlanIssue, ...]:
        """Issues with severity ``"error"``."""
        return tuple(i for i in self.issues if i.is_error)

    @property
    def warnings(self) -> tuple[PlanIssue, ...]:
        """Issues with severity ``"warning"``."""
        return tuple(i for i in self.issues if not i.is_error)

    def issue(self, code: str) -> PlanIssue | None:
        """Return the first issue with ``code``, or ``None``.

        Args:
            code: ``"V1"`` to ``"V20"``.

        Returns:
            The issue, if any.

        """
        return next((i for i in self.issues if i.code == code), None)

    def to_dict(self) -> dict[str, Any]:
        """Return the part of the plan saved in the manifest.

        Returns:
            ``issues``, ``estimate``, ``n_takes`` and ``provisional``.

        """
        return {
            "issues": [i.to_dict() for i in self.issues],
            "estimate": self.estimate.to_dict(),
            "n_takes": len(self.takes),
            "provisional": self.provisional,
        }


# -- A1: expansion -------------------------------------------------------------


def _requested_points(
    sweep: ExplicitLineTimes | FrequencyGrid,
) -> list[tuple[float | None, float | None, float]]:
    if isinstance(sweep, ExplicitLineTimes):
        return [(None, None, ltm) for ltm in sweep.line_times_us]
    return [
        (f, lpp, US_PER_S / (f * lpp))
        for f in sweep.frequencies_hz
        for lpp in sweep.lines_per_period
    ]


def round_line_time(requested_us: float, rounding: str) -> int:
    """Round a requested line time to whole µs (A1, step 2).

    Args:
        requested_us: Requested ``ltm``, in µs.
        rounding: ``"nearest"`` (``floor(x + 0.5)``, ties up), ``"down"`` or
            ``"up"``.

    Returns:
        The rounded ``ltm``. Values within 1e-9 of an integer are that
        integer, so float noise never moves a value by 1 µs.

    """
    nearest = round(requested_us)
    if abs(requested_us - nearest) <= _ROUND_EPSILON * max(1.0, requested_us):
        return int(nearest)
    if rounding == "down":
        return math.floor(requested_us)
    if rounding == "up":
        return math.ceil(requested_us)
    return math.floor(requested_us + 0.5)


def _integration_us(rule: IntegrationRule, line_time_us: int) -> tuple[int, bool]:
    """Return ``(int, capped)`` given by the rule."""
    if isinstance(rule, FixedIntegration):
        return rule.integration_time_us, False
    if isinstance(rule, LineTimeMinus):
        value = line_time_us - rule.margin_us
    else:
        assert isinstance(rule, FractionOfLineTime)  # noqa: S101
        value = math.floor(rule.fraction * line_time_us + _ROUND_EPSILON)
    if rule.cap_us is not None and value > rule.cap_us:
        return rule.cap_us, True
    return value, False


def _n_lines_requested(
    rule: LengthRule, line_time_us: int, frequency_hz: float | None
) -> int | None:
    """Lines given by the length rule, or ``None`` if it does not apply (V7)."""
    ltm = max(line_time_us, 1)
    if isinstance(rule, FixedLines):
        return rule.n_lines
    if isinstance(rule, FixedDuration):
        return max(1, ceil_div(round(rule.duration_s * US_PER_S), ltm))
    assert isinstance(rule, FixedPeriods)  # noqa: S101
    if frequency_hz is None:
        return None
    lines = rule.periods * US_PER_S / (frequency_hz * ltm)
    return max(1, math.ceil(lines - _ROUND_EPSILON * max(1.0, lines)))


def background_lines(
    settings: SensorSettings,
    lines: int,
    max_duration_s: float,
    lines_per_frame: int,
) -> int:
    """Return the lines of a background capture (A6, step 2).

    Args:
        settings: Settings of the capture.
        lines: ``BackgroundOptions.lines``.
        max_duration_s: ``BackgroundOptions.max_duration_s``.
        lines_per_frame: ``L``.

    Returns:
        ``max(L, ceil_L(min(lines, ceil(max_duration_s / ltm))))``.

    """
    by_time = ceil_div(round(max_duration_s * US_PER_S), settings.line_time_us)
    wanted = min(lines, by_time)
    return max(lines_per_frame, ceil_div(wanted, lines_per_frame) * lines_per_frame)


def is_in_onedrive(path: Path) -> bool:
    """Tell whether a folder is synchronized by OneDrive (V16).

    Args:
        path: Folder to check; it may not exist.

    Returns:
        Whether it is under one of the ``OneDrive*`` environment folders, or a
        component of its path starts with ``OneDrive``.

    """
    absolute = Path(os.path.abspath(path))  # noqa: PTH100 (no resolve: may not exist)
    for variable in _ONEDRIVE_VARIABLES:
        root = os.environ.get(variable)
        if root and absolute.is_relative_to(Path(os.path.abspath(root))):  # noqa: PTH100
            return True
    return any(part.lower().startswith("onedrive") for part in absolute.parts)


class _Issues:
    """Collects issues per code, with the takes they affect."""

    def __init__(self) -> None:
        self.issues: list[PlanIssue] = []

    def add(  # noqa: PLR0913
        self,
        code: str,
        severity: str,
        message: str,
        takes: Sequence[int] = (),
        field_name: str | None = None,
    ) -> None:
        self.issues.append(
            PlanIssue(code, severity, message, tuple(sorted(set(takes))), field_name)  # type: ignore[arg-type]
        )


@dataclass
class _Expansion:
    points: list[SweepPoint]
    point_issues: dict[str, list[int]]
    rounding_error: float
    integration_violations: list[tuple[int, str]]


def _expand(
    config: MeasurementConfig, gain: int, offset: int, lines_per_frame: int
) -> _Expansion:
    points: list[SweepPoint] = []
    flagged: dict[str, list[int]] = {
        "V1": [],
        "V2": [],
        "V4cap": [],
        "V5": [],
        "V8": [],
    }
    violations: list[tuple[int, str]] = []
    max_error = 0.0
    low, high = LINE_TIME_RANGE_US
    for index, (frequency, lpp, requested) in enumerate(
        _requested_points(config.sweep)
    ):
        ltm = round_line_time(requested, config.line_time_rounding)
        if ltm != requested:
            flagged["V2"].append(index)
            max_error = max(max_error, abs(ltm - requested) / requested)
        integration, capped = _integration_us(config.integration, ltm)
        settings = None
        if not low <= ltm <= high:
            flagged["V1"].append(index)
        else:
            if capped:
                flagged["V4cap"].append(index)
            try:
                settings = SensorSettings(gain, offset, integration, ltm)
            except InvalidSettingsError as error:
                violations.extend((index, v) for v in error.violations)
        n_requested = _n_lines_requested(config.length, ltm, frequency)
        if n_requested is None:
            n_requested = 0
        n_lines = ceil_div(n_requested, lines_per_frame) * lines_per_frame
        if n_lines != n_requested and n_requested > 0:
            flagged["V5"].append(index)
        effective_lpp = None
        if frequency is not None:
            effective_lpp = US_PER_S / (frequency * max(ltm, 1))
            if effective_lpp < MIN_LINES_PER_PERIOD:
                flagged["V8"].append(index)
        points.append(
            SweepPoint(
                index=index,
                frequency_hz=frequency,
                lines_per_period_requested=lpp,
                line_time_us_requested=requested,
                line_time_us=ltm,
                integration_time_us=integration,
                settings=settings,
                lines_per_period=effective_lpp,
                n_lines_requested=n_requested,
                n_lines=n_lines,
                background_key=None,
            )
        )
    return _Expansion(points, flagged, max_error, violations)


def _takes(points: Sequence[SweepPoint], repetitions: int, order: str) -> list[Take]:
    if order == "interleaved":
        pairs = [(p, r) for r in range(repetitions) for p in points]
    else:
        pairs = [(p, r) for p in points for r in range(repetitions)]
    return [Take(i, p, r) for i, (p, r) in enumerate(pairs)]


def plan_measurement(  # noqa: C901, PLR0912, PLR0915
    config: MeasurementConfig, context: PlanContext | None = None
) -> MeasurementPlan:
    """Expand, validate and estimate a measurement (A1–A3).

    Pure: it never touches the hardware. The issue codes are those of the
    SDS (V1–V19; V3 is unused and V20 cannot occur in deliverable 1, because
    ``"inline"`` is an error V13).

    Args:
        config: The configuration.
        context: Device, session and disk; ``None`` plans without a device.

    Returns:
        The plan; ``plan.ok`` tells whether it can be measured.

    """
    ctx = context if context is not None else PlanContext()
    info = ctx.info
    lines_per_frame = (
        info.lines_per_frame if info is not None else DEFAULT_LINES_PER_FRAME
    )
    n_pixels = info.n_pixels if info is not None else N_PIXELS
    max_read = ctx.max_read_lines
    if max_read is None:
        max_read = info.max_read_lines if info is not None else DEFAULT_MAX_READ_LINES
    base = (
        ctx.current_settings if ctx.current_settings is not None else DEFAULT_SETTINGS
    )
    gain = config.gain if config.gain is not None else base.gain
    offset = config.offset if config.offset is not None else base.offset
    processor = ctx.processor
    session_background = ctx.background
    if session_background is None and processor is not None:
        session_background = processor.background
    save = config.save
    issues = _Issues()

    expansion = _expand(config, gain, offset, lines_per_frame)
    points = expansion.points

    # Backgrounds by key (A6).
    session_mode = processor.config.background_mode if processor is not None else None
    if config.background.capture:
        effective_mode: str | None = "reference"
    elif session_mode == "reference":
        effective_mode = "reference"
    else:
        effective_mode = session_mode
    distinct: list[SensorSettings] = []
    for point in points:
        if point.settings is not None and point.settings not in distinct:
            distinct.append(point.settings)
    origins: list[str] = []
    bg_lines: list[int] = []
    if config.background.capture:
        camera_id = info.camera_id if info is not None else None
        for settings in distinct:
            reuse = (
                config.background.reuse_session
                and session_background is not None
                and session_background.matches(settings)
                and (camera_id is None or session_background.camera_id == camera_id)
                and session_background.n_pixels == n_pixels
            )
            origins.append("session" if reuse else "captured")
            bg_lines.append(
                background_lines(
                    settings,
                    config.background.lines,
                    config.background.max_duration_s,
                    lines_per_frame,
                )
            )
        points = [
            _with_key(p, distinct.index(p.settings) if p.settings is not None else None)
            for p in points
        ]
    elif effective_mode == "reference" and session_background is not None:
        origins.append("session")
        bg_lines.append(session_background.n_lines)
        points = [_with_key(p, 0) for p in points]

    takes = _takes(points, config.repetitions, config.order)
    takes_of: dict[int, list[int]] = {}
    for take in takes:
        takes_of.setdefault(take.point.index, []).append(take.index)

    def takes_for(point_indices: Sequence[int]) -> list[int]:
        return [t for p in point_indices for t in takes_of.get(p, [])]

    # Point issues: V1, V2, V4, V5, V6, V7, V8.
    flagged = expansion.point_issues
    if flagged["V1"]:
        example = points[flagged["V1"][0]].line_time_us
        low, high = LINE_TIME_RANGE_US
        message = (
            f"El line time de {len(flagged['V1'])} punto(s) queda fuera de "
            f"{low}–{high} µs (por ejemplo, {example} µs). No se recorta"
        )
        if isinstance(config.sweep, FrequencyGrid):
            message += (
                f": f · líneas por período debe estar entre {US_PER_S / high:.2f} y "
                f"{US_PER_S / low:.0f} Hz"
            )
        issues.add("V1", "error", message, takes_for(flagged["V1"]), "sweep")
    if flagged["V2"]:
        issues.add(
            "V2",
            "warning",
            f"{len(flagged['V2'])} line time(s) redondeado(s) a µs enteros "
            f"(máx. {expansion.rounding_error:.2%})",
            takes_for(flagged["V2"]),
            "line_time_rounding",
        )
    if expansion.integration_violations:
        by_point: dict[int, list[str]] = {}
        for index, violation in expansion.integration_violations:
            by_point.setdefault(index, []).append(violation)
        first = next(iter(by_point.values()))
        issues.add(
            "V4",
            "error",
            f"Integración inválida en {len(by_point)} punto(s): {'; '.join(first)}",
            takes_for(list(by_point)),
            "integration",
        )
    if flagged["V4cap"]:
        issues.add(
            "V4",
            "warning",
            f"La integración quedó limitada por cap_us en {len(flagged['V4cap'])} "
            "punto(s)",
            takes_for(flagged["V4cap"]),
            "integration",
        )
    if flagged["V5"]:
        issues.add(
            "V5",
            "warning",
            f"Largo redondeado hacia arriba a bloques de {lines_per_frame} líneas en "
            f"{len(flagged['V5'])} punto(s)",
            takes_for(flagged["V5"]),
            "length",
        )
    too_long = [p.index for p in points if p.n_lines > max_read]
    if too_long:
        issues.add(
            "V6",
            "error",
            f"{len(too_long)} punto(s) superan {max_read} líneas por toma: "
            "requiere lectura por stream (entregable 2)",
            takes_for(too_long),
            "length",
        )
    if isinstance(config.length, FixedPeriods) and isinstance(
        config.sweep, ExplicitLineTimes
    ):
        issues.add(
            "V7",
            "error",
            "El largo por períodos requiere un barrido por frecuencias",
            field_name="length",
        )
    seen: dict[tuple[SensorSettings, int], int] = {}
    duplicates = []
    for point in points:
        if point.settings is None:
            continue
        key = (point.settings, point.n_lines)
        if key in seen:
            duplicates.append(point.index)
        else:
            seen[key] = point.index
    if flagged["V8"]:
        issues.add(
            "V8",
            "warning",
            f"Menos de {MIN_LINES_PER_PERIOD:g} líneas por período en "
            f"{len(flagged['V8'])} punto(s): submuestreo",
            takes_for(flagged["V8"]),
            "sweep",
        )
    if duplicates:
        issues.add(
            "V8",
            "warning",
            f"{len(duplicates)} punto(s) duplicados tras redondear",
            takes_for(duplicates),
            "sweep",
        )

    # Processing: V9, V10, V11, V12, V13, V17.
    wants_processing = save.peaks or save.spectra
    resolved = processor.resolved if processor is not None else None
    if save.peaks and effective_mode == "none":
        issues.add(
            "V9",
            "warning",
            "Picos sin resta de fondo: pueden caer en el faldón de DC",
            field_name="background",
        )
    if (
        not config.background.capture
        and effective_mode == "reference"
        and session_background is not None
    ):
        stale = [
            t.index
            for t in takes
            if t.point.settings is not None
            and not session_background.matches(t.point.settings)
        ]
        if stale:
            issues.add(
                "V10",
                "warning",
                f"El fondo de la sesión no coincide con los parámetros de {len(stale)} "
                "toma(s) (fondo desactualizado)",
                stale,
                "background",
            )
    if not save.raw:
        if not wants_processing:
            issues.add(
                "V11",
                "error",
                "Sin señal cruda, ni picos ni transformada: no se guardaría "
                "ninguna señal",
                field_name="save",
            )
        else:
            issues.add(
                "V11",
                "warning",
                "Sin señal cruda no se podrá reprocesar: requiere confirmación",
                field_name="save",
            )
    if save.spectra and resolved is not None:
        factor = (
            resolved.length_opd
            * SPECTRA_ITEMSIZE[save.spectra_dtype]
            / (BYTES_PER_COUNT * n_pixels)
        )
        if factor > SPECTRA_WARNING_FACTOR:
            issues.add(
                "V12",
                "warning",
                f"La transformada ocupa {factor:.1f} veces la señal cruda",
                field_name="save",
            )
    if config.processing_timing != "after_take":
        if config.processing_timing == "after_measurement" and not save.raw:
            message = "Procesar al final de la medición requiere la señal cruda"
        else:
            message = (
                f"processing_timing={config.processing_timing!r} llega en el "
                "entregable 2; usar 'after_take'"
            )
        issues.add("V13", "error", message, field_name="processing_timing")
    if wants_processing and processor is None:
        issues.add(
            "V17",
            "error",
            "Se pidieron picos o transformada sin configuración de procesamiento",
            field_name="save",
        )
    if processor is not None:
        if processor.n_pixels != n_pixels:
            issues.add(
                "V17",
                "error",
                f"El procesamiento es para {processor.n_pixels} píxeles y el equipo "
                f"tiene {n_pixels}",
            )
        if wants_processing:
            for warning in processor.resolved.warnings:
                issues.add("V17", "warning", warning)

    # V14: bit depth.
    depths = sorted({s.bit_depth for s in distinct}, reverse=True)
    if len(depths) > 1:
        issues.add(
            "V14",
            "warning",
            "La profundidad de bit cambia entre tomas ("
            + ", ".join(str(d) for d in depths)
            + " bit): las amplitudes no son directamente comparables",
        )

    estimate = _estimate(
        config,
        takes,
        distinct,
        origins,
        bg_lines,
        base,
        lines_per_frame,
        n_pixels,
        resolved.length_opd if resolved is not None and processor is not None else None,
        ctx.cost,
    )

    # V15, V16, V18, V19.
    if ctx.free_disk_bytes is not None:
        free = ctx.free_disk_bytes
        if free < DISK_ERROR_FACTOR * estimate.bytes_total:
            issues.add(
                "V15",
                "error",
                f"Espacio libre insuficiente: {free / MB:.0f} MB libres y se estiman "
                f"{estimate.bytes_total / MB:.0f} MB",
            )
        elif free < DISK_WARNING_FACTOR * estimate.bytes_total:
            issues.add(
                "V15",
                "warning",
                f"Queda poco espacio libre: {free / MB:.0f} MB libres y se estiman "
                f"{estimate.bytes_total / MB:.0f} MB",
            )
    if ctx.data_root is not None and is_in_onedrive(ctx.data_root):
        issues.add(
            "V16",
            "warning",
            "La carpeta de datos está en OneDrive: puede bloquear archivos al "
            "renombrar y subir gigabytes",
        )
    if estimate.duration_s > LONG_MEASUREMENT_S:
        issues.add(
            "V18",
            "warning",
            f"La medición dura ≈ {estimate.duration_s / 3600:.1f} h",
        )
    if info is None:
        issues.add(
            "V19",
            "warning",
            "Plan provisional, sin equipo conectado: se revalida al iniciar",
        )

    return MeasurementPlan(
        config=config,
        points=tuple(points),
        takes=tuple(takes),
        distinct_settings=tuple(distinct),
        background_origins=tuple(origins),
        background_lines=tuple(bg_lines),
        resolved=resolved,
        effective_background_mode=effective_mode,
        issues=tuple(issues.issues),
        estimate=estimate,
        provisional=info is None,
        lines_per_frame=lines_per_frame,
        n_pixels=n_pixels,
        max_read_lines=max_read,
    )


def _with_key(point: SweepPoint, key: int | None) -> SweepPoint:
    return replace(point, background_key=key)


def take_bytes(  # noqa: PLR0913
    n_lines: int,
    config: MeasurementConfig,
    lines_per_frame: int,
    n_pixels: int,
    length_opd: int | None,
    cost: CostModel,
) -> dict[str, int]:
    """Return the estimated bytes of one take file, by kind (A3).

    Args:
        n_lines: Lines of the take.
        config: The configuration (what to save, compression).
        lines_per_frame: ``L``.
        n_pixels: ``P``.
        length_opd: Bins of the transform, or ``None`` without processor.
        cost: Coefficients (gzip ratio).

    Returns:
        ``raw``, ``spectra``, ``peaks``, ``times`` and ``overhead``.

    """
    save = config.save
    ratio = cost.gzip_ratio_raw if save.compression == "gzip" else 1.0
    processing = length_opd is not None
    return {
        "raw": round(n_lines * n_pixels * BYTES_PER_COUNT * ratio) if save.raw else 0,
        "spectra": (
            n_lines * length_opd * SPECTRA_ITEMSIZE[save.spectra_dtype]  # type: ignore[operator]
            if save.spectra and processing
            else 0
        ),
        "peaks": PEAK_BYTES_PER_LINE * n_lines if save.peaks and processing else 0,
        "times": TIME_BYTES_PER_LINE * n_lines
        + RATE_OBS_BYTES_PER_BLOCK * ceil_div(n_lines, lines_per_frame),
        "overhead": FILE_OVERHEAD_BYTES,
    }


def _estimate(  # noqa: PLR0913
    config: MeasurementConfig,
    takes: Sequence[Take],
    distinct: Sequence[SensorSettings],
    origins: Sequence[str],
    bg_lines: Sequence[int],
    current: SensorSettings,
    lines_per_frame: int,
    n_pixels: int,
    length_opd: int | None,
    cost: CostModel,
) -> Estimate:
    kinds = dict.fromkeys(
        ("raw", "spectra", "peaks", "times", "background", "overhead"), 0
    )
    write_rate = cost.write_mb_s * MB
    background_s = 0.0
    previous = current
    background_bytes = 0
    for settings, origin, n_ref in zip(distinct, origins, bg_lines, strict=False):
        background_bytes += BACKGROUND_COUNTS_BYTES_PER_PIXEL * n_pixels
        if origin != "captured":
            continue
        background_s += (
            cost.apply_s
            + cost.stream_start_s
            + settings.read_duration_s(n_ref, lines_per_frame)
        )
        if config.background.save_lines:
            background_bytes += BYTES_PER_COUNT * n_pixels * n_ref
        previous = settings
    if origins:
        kinds["background"] = background_bytes
        kinds["overhead"] += FILE_OVERHEAD_BYTES
    read_s = overhead_s = processing_s = write_s = 0.0
    per_take = []
    wants_processing = config.save.peaks or config.save.spectra
    for take in takes:
        settings = take.point.settings
        n = take.point.n_lines
        t_overhead = cost.stream_start_s
        if settings is not None and settings != previous:
            t_overhead += cost.apply_s + config.settle_s
            previous = settings
        t_read = (
            settings.read_duration_s(n, lines_per_frame)
            if settings is not None
            else n * take.point.line_time_us / US_PER_S
        )
        t_proc = (
            cost.processing_s(n, length_opd)
            if wants_processing and length_opd is not None
            else 0.0
        )
        sizes = take_bytes(n, config, lines_per_frame, n_pixels, length_opd, cost)
        t_write = sum(sizes.values()) / write_rate
        if config.save.compression == "gzip" and config.save.raw:
            t_write += n * n_pixels * BYTES_PER_COUNT / (cost.gzip_mb_s * MB)
        for kind, size in sizes.items():
            kinds[kind] += size
        read_s += t_read
        overhead_s += t_overhead
        processing_s += t_proc
        write_s += t_write
        per_take.append(t_read + t_overhead + t_proc + t_write)
    kinds["overhead"] += MANIFEST_BASE_BYTES + MANIFEST_TAKE_BYTES * len(takes)
    write_s += kinds["background"] / write_rate
    duration = background_s + read_s + overhead_s + processing_s + write_s
    return Estimate(
        duration_s=duration,
        read_s=read_s,
        background_s=background_s,
        overhead_s=overhead_s,
        processing_s=processing_s,
        write_s=write_s,
        bytes_total=sum(kinds.values()),
        bytes_by_kind=kinds,
        take_duration_s=tuple(per_take),
    )

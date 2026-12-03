"""Measurement configuration: sweep, per-point rules, saving and policies.

Every type is a frozen dataclass with ``to_dict()`` and ``from_dict()``. The
unions (sweep, integration rule, length rule) carry the key ``"kind"``.
``__post_init__`` checks what does not depend on the device (types and the
ranges of the SDS table) and raises :class:`MeasurementConfigError`; what
depends on the device or on several fields is checked by
:func:`~hfoct.acquisition.plan.plan_measurement`.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any, ClassVar, Literal, Self

from hfoct.acquisition.errors import CONFIG_CODE, MeasurementConfigError, PlanIssue
from hfoct.spectrometer.settings import (
    GAIN_RANGE,
    INTEGRATION_TIME_RANGE_US,
    LINE_TIME_RANGE_US,
    OFFSET_RANGE,
)

MAX_SWEEP_POINTS = 10_000
MAX_REPETITIONS = 1000
MAX_SETTLE_S = 60.0
MAX_NAME_LENGTH = 60
MAX_RETRIES = 100
MAX_RETRY_DELAY_S = 600.0
MIN_LINE_TIME_MARGIN_US = 2
MAX_GZIP_LEVEL = 9

Rounding = Literal["nearest", "down", "up"]
Order = Literal["consecutive", "interleaved"]
ProcessingTiming = Literal["after_take", "after_measurement", "inline", "auto"]
ROUNDING_MODES: tuple[str, ...] = ("nearest", "down", "up")
ORDERS: tuple[str, ...] = ("consecutive", "interleaved")
PROCESSING_TIMINGS: tuple[str, ...] = (
    "after_take",
    "after_measurement",
    "inline",
    "auto",
)
SPECTRA_DTYPES: tuple[str, ...] = ("float32", "float64")
COMPRESSIONS: tuple[str, ...] = ("none", "gzip")
AFTER_RETRIES: tuple[str, ...] = ("skip", "abort")


# -- validation helpers --------------------------------------------------------


def _fail(message: str, field_name: str, code: str = CONFIG_CODE) -> None:
    issue = PlanIssue(code, "error", message, field=field_name)
    raise MeasurementConfigError(message, (issue,))


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _int(name: str, value: object, low: int, high: int | None = None) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or (isinstance(value, float) and not value.is_integer())
    ):
        _fail(f"{name} debe ser un entero (se recibió {value!r})", name)
    number = int(value)  # type: ignore[arg-type]
    if number < low or (high is not None and number > high):
        limit = f"entre {low} y {high}" if high is not None else f"≥ {low}"
        _fail(f"{name} debe estar {limit} (se recibió {number})", name)
    return number


def _optional_int(name: str, value: object, low: int, high: int) -> int | None:
    return None if value is None else _int(name, value, low, high)


def _float(  # noqa: PLR0913
    name: str,
    value: object,
    *,
    low: float,
    high: float = math.inf,
    low_open: bool = False,
    high_open: bool = False,
    code: str = CONFIG_CODE,
) -> float:
    if not _is_number(value) or not math.isfinite(float(value)):  # type: ignore[arg-type]
        _fail(f"{name} debe ser un número finito (se recibió {value!r})", name, code)
    number = float(value)  # type: ignore[arg-type]
    below = number <= low if low_open else number < low
    above = number >= high if high_open else number > high
    if below or above:
        left = "(" if low_open else "["
        right = ")" if high_open else "]"
        _fail(
            f"{name} debe estar en {left}{low:g}, {high:g}{right} "
            f"(se recibió {number:g})",
            name,
            code,
        )
    return number


def _bool(name: str, value: object) -> bool:
    if not isinstance(value, bool):
        _fail(f"{name} debe ser verdadero o falso (se recibió {value!r})", name)
    return bool(value)


def _choice(name: str, value: object, choices: tuple[str, ...]) -> str:
    if value not in choices:
        options = ", ".join(repr(c) for c in choices)
        _fail(f"{name} debe ser uno de {options} (se recibió {value!r})", name)
    return str(value)


def _positive_values(name: str, values: object) -> tuple[float, ...]:
    """Check a non-empty list of finite positive numbers (V7)."""
    if isinstance(values, str | bytes) or not hasattr(values, "__iter__"):
        _fail(f"{name} debe ser una lista de números", name, "V7")
    items = tuple(values)  # type: ignore[arg-type]
    if not items:
        _fail(f"{name} no puede estar vacía", name, "V7")
    if len(items) > MAX_SWEEP_POINTS:
        _fail(
            f"{name} tiene {len(items)} valores; el máximo es {MAX_SWEEP_POINTS}",
            name,
            "V7",
        )
    out = []
    for item in items:
        if not _is_number(item) or not math.isfinite(item) or item <= 0:
            _fail(
                f"{name} debe tener solo números finitos y > 0 (se recibió {item!r})",
                name,
                "V7",
            )
        out.append(float(item))
    return tuple(out)


def _set(obj: object, name: str, value: object) -> None:
    object.__setattr__(obj, name, value)


# -- serialization helpers -----------------------------------------------------


def _plain(value: object) -> object:
    if isinstance(value, tuple):
        return [_plain(v) for v in value]
    if hasattr(value, "to_dict"):
        return value.to_dict()  # type: ignore[union-attr]
    return value


def _fields_dict(obj: object) -> dict[str, Any]:
    return {f.name: _plain(getattr(obj, f.name)) for f in fields(obj)}  # type: ignore[arg-type]


def _check_mapping(data: object, what: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        msg = f"{what} debe ser un diccionario, no {type(data).__name__}"
        raise MeasurementConfigError(msg, (PlanIssue(CONFIG_CODE, "error", msg),))
    return data


def _build[T](cls: type[T], data: Mapping[str, Any], what: str) -> T:
    names = {f.name for f in fields(cls)}  # type: ignore[arg-type]
    unknown = sorted(set(data) - names - {"kind"}, key=str)
    if unknown:
        msg = f"{what}: claves desconocidas {unknown}"
        raise MeasurementConfigError(msg, (PlanIssue(CONFIG_CODE, "error", msg),))
    kwargs = {k: v for k, v in data.items() if k != "kind"}
    try:
        return cls(**kwargs)
    except TypeError as error:
        msg = f"{what}: {error}"
        raise MeasurementConfigError(
            msg, (PlanIssue(CONFIG_CODE, "error", msg),)
        ) from error


def _from_union[T](data: object, kinds: Mapping[str, type[T]], what: str) -> T:
    mapping = _check_mapping(data, what)
    kind = mapping.get("kind")
    if kind not in kinds:
        msg = f"{what}: «kind» debe ser uno de {sorted(kinds)} (se recibió {kind!r})"
        raise MeasurementConfigError(msg, (PlanIssue(CONFIG_CODE, "error", msg),))
    return _build(kinds[kind], mapping, what)


class _Serializable:
    """``to_dict``/``from_dict`` for the simple dataclasses of this module."""

    kind: ClassVar[str | None] = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary.

        Returns:
            The fields, with tuples as lists and, for the members of a union,
            the key ``"kind"`` first.

        """
        data = _fields_dict(self)
        return {"kind": self.kind, **data} if self.kind is not None else data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build an instance from :meth:`to_dict` output.

        Missing keys take their default value.

        Args:
            data: Mapping with some or all of the fields.

        Returns:
            The validated instance.

        Raises:
            MeasurementConfigError: If ``data`` is not a mapping, has unknown
                keys, a ``kind`` of another type, or invalid values.

        """
        mapping = _check_mapping(data, cls.__name__)
        if cls.kind is not None and mapping.get("kind", cls.kind) != cls.kind:
            msg = f"{cls.__name__}: «kind» debe ser {cls.kind!r}"
            raise MeasurementConfigError(msg, (PlanIssue(CONFIG_CODE, "error", msg),))
        return _build(cls, mapping, cls.__name__)


# -- sweep ---------------------------------------------------------------------


@dataclass(frozen=True)
class ExplicitLineTimes(_Serializable):
    """Explicit list of requested line times.

    Attributes:
        line_times_us: Requested ``ltm`` of each point, in µs; may be
            fractional. From 1 to 10 000 finite positive values.

    """

    kind: ClassVar[str] = "explicit"
    line_times_us: tuple[float, ...]

    def __post_init__(self) -> None:
        """Validate the list (V7).

        Raises:
            MeasurementConfigError: If the list is empty, too long, or has a
                non-finite or non-positive value.

        """
        _set(
            self, "line_times_us", _positive_values("line_times_us", self.line_times_us)
        )


@dataclass(frozen=True)
class FrequencyGrid(_Serializable):
    """Frequencies × lines per period: ``ltm = 1e6 / (f · lpp)``.

    Points are ordered with the frequency outside and ``lpp`` inside.

    Attributes:
        frequencies_hz: Frequencies of the sweep, in Hz.
        lines_per_period: Requested lines per period of each frequency.

    """

    kind: ClassVar[str] = "frequency_grid"
    frequencies_hz: tuple[float, ...]
    lines_per_period: tuple[float, ...]

    def __post_init__(self) -> None:
        """Validate both lists (V7).

        Raises:
            MeasurementConfigError: If a list is empty or has a non-finite or
                non-positive value, or the grid has more than 10 000 points.

        """
        frequencies = _positive_values("frequencies_hz", self.frequencies_hz)
        lpp = _positive_values("lines_per_period", self.lines_per_period)
        if len(frequencies) * len(lpp) > MAX_SWEEP_POINTS:
            _fail(
                f"El barrido tiene {len(frequencies) * len(lpp)} puntos; "
                f"el máximo es {MAX_SWEEP_POINTS}",
                "frequencies_hz",
                "V7",
            )
        _set(self, "frequencies_hz", frequencies)
        _set(self, "lines_per_period", lpp)


Sweep = ExplicitLineTimes | FrequencyGrid
SWEEP_KINDS: dict[str, type[Sweep]] = {
    ExplicitLineTimes.kind: ExplicitLineTimes,
    FrequencyGrid.kind: FrequencyGrid,
}


# -- integration rules -----------------------------------------------------------


@dataclass(frozen=True)
class FixedIntegration(_Serializable):
    """The same integration time in every take.

    Attributes:
        integration_time_us: Integration time, 1 to 32 767 µs.

    """

    kind: ClassVar[str] = "fixed"
    integration_time_us: int = 1

    def __post_init__(self) -> None:
        """Validate the range.

        Raises:
            MeasurementConfigError: If out of 1–32 767 µs.

        """
        low, high = INTEGRATION_TIME_RANGE_US
        _set(
            self,
            "integration_time_us",
            _int("integration_time_us", self.integration_time_us, low, high),
        )


@dataclass(frozen=True)
class LineTimeMinus(_Serializable):
    """``int = ltm − margin_us``, optionally capped.

    Attributes:
        margin_us: Dead time, at least 2 µs (manual rule ``int ≤ ltm − 2``).
        cap_us: Upper limit of ``int``; applying it gives a warning.

    """

    kind: ClassVar[str] = "line_time_minus"
    margin_us: int = MIN_LINE_TIME_MARGIN_US
    cap_us: int | None = None

    def __post_init__(self) -> None:
        """Validate the margin and the cap.

        Raises:
            MeasurementConfigError: If the margin is below 2 µs or the cap is
                out of 1–32 767 µs.

        """
        _set(
            self,
            "margin_us",
            _int(
                "margin_us",
                self.margin_us,
                MIN_LINE_TIME_MARGIN_US,
                LINE_TIME_RANGE_US[1],
            ),
        )
        low, high = INTEGRATION_TIME_RANGE_US
        _set(self, "cap_us", _optional_int("cap_us", self.cap_us, low, high))


@dataclass(frozen=True)
class FractionOfLineTime(_Serializable):
    """``int = floor(fraction · ltm)``, optionally capped.

    Attributes:
        fraction: Fraction of the line time, ``0 < fraction < 1``.
        cap_us: Upper limit of ``int``; applying it gives a warning.

    """

    kind: ClassVar[str] = "fraction"
    fraction: float = 0.5
    cap_us: int | None = None

    def __post_init__(self) -> None:
        """Validate the fraction and the cap.

        Raises:
            MeasurementConfigError: If ``fraction`` is not in ``(0, 1)`` or the
                cap is out of 1–32 767 µs.

        """
        _set(
            self,
            "fraction",
            _float(
                "fraction", self.fraction, low=0, high=1, low_open=True, high_open=True
            ),
        )
        low, high = INTEGRATION_TIME_RANGE_US
        _set(self, "cap_us", _optional_int("cap_us", self.cap_us, low, high))


IntegrationRule = FixedIntegration | LineTimeMinus | FractionOfLineTime
INTEGRATION_KINDS: dict[str, type[IntegrationRule]] = {
    FixedIntegration.kind: FixedIntegration,
    LineTimeMinus.kind: LineTimeMinus,
    FractionOfLineTime.kind: FractionOfLineTime,
}


# -- length rules ----------------------------------------------------------------


@dataclass(frozen=True)
class FixedLines(_Serializable):
    """A fixed number of lines per take.

    Attributes:
        n_lines: Requested lines, at least 1. Rounded up to whole blocks.

    """

    kind: ClassVar[str] = "lines"
    n_lines: int = 400

    def __post_init__(self) -> None:
        """Validate the number.

        Raises:
            MeasurementConfigError: If below 1.

        """
        _set(self, "n_lines", _int("n_lines", self.n_lines, 1))


@dataclass(frozen=True)
class FixedDuration(_Serializable):
    """A fixed duration per take: ``n = ceil(duration_us / ltm)``.

    Attributes:
        duration_s: Duration of each take, in s, finite and > 0.

    """

    kind: ClassVar[str] = "duration"
    duration_s: float = 1.0

    def __post_init__(self) -> None:
        """Validate the duration.

        Raises:
            MeasurementConfigError: If not finite or not positive.

        """
        _set(
            self,
            "duration_s",
            _float("duration_s", self.duration_s, low=0, low_open=True),
        )


@dataclass(frozen=True)
class FixedPeriods(_Serializable):
    """A fixed number of periods per take; only with :class:`FrequencyGrid`.

    ``n = ceil(periods · 1e6 / (f · ltm))`` with the applied ``ltm``.

    Attributes:
        periods: Periods of the modulation per take, finite and > 0.

    """

    kind: ClassVar[str] = "periods"
    periods: float = 10.0

    def __post_init__(self) -> None:
        """Validate the number of periods.

        Raises:
            MeasurementConfigError: If not finite or not positive.

        """
        _set(self, "periods", _float("periods", self.periods, low=0, low_open=True))


LengthRule = FixedLines | FixedDuration | FixedPeriods
LENGTH_KINDS: dict[str, type[LengthRule]] = {
    FixedLines.kind: FixedLines,
    FixedDuration.kind: FixedDuration,
    FixedPeriods.kind: FixedPeriods,
}


# -- options -------------------------------------------------------------------


@dataclass(frozen=True)
class SaveOptions(_Serializable):
    """What each take file holds. Times and configuration are always saved.

    Attributes:
        raw: Save the raw counts.
        peaks: Save the peaks of each line.
        spectra: Save the transform of each line.
        spectra_dtype: ``"float32"`` or ``"float64"``.
        compression: ``"none"`` or ``"gzip"`` (with shuffle), for ``raw`` and
            ``spectra``.
        gzip_level: 1 to 9.

    """

    raw: bool = True
    peaks: bool = True
    spectra: bool = False
    spectra_dtype: str = "float32"
    compression: str = "none"
    gzip_level: int = 1

    def __post_init__(self) -> None:
        """Validate types and choices.

        Raises:
            MeasurementConfigError: If a value is of the wrong type or not one
                of the choices.

        """
        for name in ("raw", "peaks", "spectra"):
            _bool(name, getattr(self, name))
        _choice("spectra_dtype", self.spectra_dtype, SPECTRA_DTYPES)
        _choice("compression", self.compression, COMPRESSIONS)
        _set(self, "gzip_level", _int("gzip_level", self.gzip_level, 1, MAX_GZIP_LEVEL))


@dataclass(frozen=True)
class BackgroundOptions(_Serializable):
    """Background capture before the takes (A6).

    Attributes:
        capture: Capture one background per distinct sensor configuration.
        lines: Lines per background, at most; at least one block is read.
        max_duration_s: Longest capture per configuration, in s.
        reuse_session: Copy the session background when it matches, instead
            of capturing it.
        save_lines: Save the captured lines besides their mean.

    """

    capture: bool = True
    lines: int = 500
    max_duration_s: float = 2.0
    reuse_session: bool = True
    save_lines: bool = True

    def __post_init__(self) -> None:
        """Validate types and ranges.

        Raises:
            MeasurementConfigError: If a value is invalid.

        """
        for name in ("capture", "reuse_session", "save_lines"):
            _bool(name, getattr(self, name))
        _set(self, "lines", _int("lines", self.lines, 1))
        _set(
            self,
            "max_duration_s",
            _float("max_duration_s", self.max_duration_s, low=0, low_open=True),
        )


@dataclass(frozen=True)
class ErrorPolicy(_Serializable):
    """What to do when a take fails (A4).

    Attributes:
        retries: Retries of a take after a retriable error, 0 to 100.
        retry_delay_s: Wait before each retry, 0 to 600 s.
        after_retries: ``"skip"`` the take or ``"abort"`` the measurement.
        accept_lost_lines: Read with ``allow_loss=True`` and keep the take.

    """

    retries: int = 2
    retry_delay_s: float = 1.0
    after_retries: str = "skip"
    accept_lost_lines: bool = False

    def __post_init__(self) -> None:
        """Validate types and ranges.

        Raises:
            MeasurementConfigError: If a value is invalid.

        """
        _set(self, "retries", _int("retries", self.retries, 0, MAX_RETRIES))
        _set(
            self,
            "retry_delay_s",
            _float("retry_delay_s", self.retry_delay_s, low=0, high=MAX_RETRY_DELAY_S),
        )
        _choice("after_retries", self.after_retries, AFTER_RETRIES)
        _bool("accept_lost_lines", self.accept_lost_lines)


# -- measurement ---------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class MeasurementConfig:
    """A measurement: a sweep of line times with repetitions.

    Attributes:
        name: Short name, 1 to 60 characters; goes into the folder name.
        description: Free text.
        operator: Who measures.
        sweep: :class:`ExplicitLineTimes` or :class:`FrequencyGrid`.
        line_time_rounding: Rounding of the requested ``ltm`` to whole µs:
            ``"nearest"`` (ties up), ``"down"`` or ``"up"``.
        integration: Integration rule of each point.
        length: Length rule of each take.
        repetitions: Takes per point, 1 to 1000.
        order: ``"consecutive"`` (p0 p0 p1 p1) or ``"interleaved"``
            (p0 p1 p0 p1).
        gain: Sensor gain; ``None`` keeps the one in force when reserving.
        offset: Sensor offset; ``None`` keeps the one in force.
        settle_s: Wait after changing settings, 0 to 60 s.
        save: What to save.
        processing_timing: When to process; only ``"after_take"`` in
            deliverable 1.
        background: Background capture.
        errors: Error policy.
        rate_tolerance: Relative rate deviation accepted (A7), ``[0, 1)``.
        restore_settings: Go back to the previous settings at the end.

    """

    name: str = "medicion"
    description: str = ""
    operator: str = ""
    sweep: Sweep
    line_time_rounding: str = "nearest"
    integration: IntegrationRule = field(default_factory=FixedIntegration)
    length: LengthRule = field(default_factory=FixedLines)
    repetitions: int = 1
    order: str = "consecutive"
    gain: int | None = None
    offset: int | None = None
    settle_s: float = 0.0
    save: SaveOptions = field(default_factory=SaveOptions)
    processing_timing: str = "after_take"
    background: BackgroundOptions = field(default_factory=BackgroundOptions)
    errors: ErrorPolicy = field(default_factory=ErrorPolicy)
    rate_tolerance: float = 0.01
    restore_settings: bool = True

    def __post_init__(self) -> None:
        """Validate types and ranges that do not depend on the device.

        Raises:
            MeasurementConfigError: If a field has an invalid type or value.

        """
        if (
            not isinstance(self.name, str)
            or not 1 <= len(self.name.strip()) <= MAX_NAME_LENGTH
        ):
            _fail(
                f"El nombre debe tener entre 1 y {MAX_NAME_LENGTH} caracteres",
                "name",
            )
        for name in ("description", "operator"):
            if not isinstance(getattr(self, name), str):
                _fail(f"{name} debe ser un texto", name)
        expected = (
            ("sweep", Sweep),
            ("integration", IntegrationRule),
            ("length", LengthRule),
            ("save", SaveOptions),
            ("background", BackgroundOptions),
            ("errors", ErrorPolicy),
        )
        for name, kind in expected:
            if not isinstance(getattr(self, name), kind):
                value = getattr(self, name)
                _fail(f"{name} tiene un tipo inválido: {type(value).__name__}", name)
        _choice("line_time_rounding", self.line_time_rounding, ROUNDING_MODES)
        _set(
            self,
            "repetitions",
            _int("repetitions", self.repetitions, 1, MAX_REPETITIONS),
        )
        _choice("order", self.order, ORDERS)
        _set(self, "gain", _optional_int("gain", self.gain, *GAIN_RANGE))
        _set(self, "offset", _optional_int("offset", self.offset, *OFFSET_RANGE))
        _set(
            self,
            "settle_s",
            _float("settle_s", self.settle_s, low=0, high=MAX_SETTLE_S),
        )
        _choice("processing_timing", self.processing_timing, PROCESSING_TIMINGS)
        _set(
            self,
            "rate_tolerance",
            _float(
                "rate_tolerance", self.rate_tolerance, low=0, high=1, high_open=True
            ),
        )
        _bool("restore_settings", self.restore_settings)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary; it is also the body of a preset.

        Returns:
            One key per field; nested types as dictionaries with ``"kind"``
            where they are a union.

        """
        return _fields_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build a configuration from :meth:`to_dict` output.

        Missing keys take their default value, except ``sweep``.

        Args:
            data: Mapping with the fields.

        Returns:
            The validated configuration.

        Raises:
            MeasurementConfigError: If ``data`` is not a mapping, has unknown
                keys, lacks ``sweep``, or has invalid values.

        """
        mapping = dict(_check_mapping(data, "La configuración"))
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(mapping) - known, key=str)
        if unknown:
            msg = f"La configuración tiene claves desconocidas: {unknown}"
            raise MeasurementConfigError(msg, (PlanIssue(CONFIG_CODE, "error", msg),))
        if "sweep" not in mapping:
            msg = "La configuración no tiene «sweep»"
            raise MeasurementConfigError(
                msg, (PlanIssue(CONFIG_CODE, "error", msg, field="sweep"),)
            )
        mapping["sweep"] = _from_union(mapping["sweep"], SWEEP_KINDS, "sweep")
        if "integration" in mapping:
            mapping["integration"] = _from_union(
                mapping["integration"], INTEGRATION_KINDS, "integration"
            )
        if "length" in mapping:
            mapping["length"] = _from_union(mapping["length"], LENGTH_KINDS, "length")
        for name, kind in (
            ("save", SaveOptions),
            ("background", BackgroundOptions),
            ("errors", ErrorPolicy),
        ):
            if name in mapping:
                mapping[name] = kind.from_dict(mapping[name])
        return _build(cls, mapping, "La configuración")

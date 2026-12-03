"""Real rate, limiting factor and notices of the live view (A3, A4), without Qt.

:class:`LiveMonitor` receives every drawn or discarded frame and summarizes a
sliding window in :class:`LiveStats`, with hysteresis so the notices do not
blink. :func:`build_notices` turns the stats, the processing configuration and
the background into :class:`Notice` objects for the notice bar.
"""

import enum
from collections import deque
from dataclasses import dataclass

import numpy as np

from hfoct.live_view.frames import EdgeSummary, LiveFrame
from hfoct.live_view.units import MS_PER_S, format_number, um
from hfoct.processing import BackgroundReference, ResolvedConfig

MIN_WINDOW_S = 2.0
"""Shortest window of the real rate; with low rates it holds 3 periods."""
EDGE_WINDOW_S = 1.0
"""Window of the edge peaks: the frames drawn in the last second."""
BELOW_TARGET_RATIO = 0.9
"""Below this fraction of the target, in two snapshots in a row, ``below_target``."""
ABOVE_TARGET_RATIO = 0.95
"""Above this fraction of the target, ``below_target`` is cleared."""
HARDWARE_RATIO = 0.9
PROCESSING_RATIO = 0.9
GUI_RATIO = 0.5
EDGE_ON_FRACTION = 0.10
"""Fraction of edge peaks that raises the notice."""
EDGE_OFF_FRACTION = 0.05
"""Fraction below which the edge notice is withdrawn."""
LOW_SNAPSHOTS = 2
_MAX_RECORDS = 100_000


class RateLimit(enum.Enum):
    """What keeps the real rate below the target (A3)."""

    NONE = "none"
    HARDWARE = "hardware"
    PROCESSING = "processing"
    GUI = "gui"
    UNKNOWN = "unknown"


class NoticeKind(enum.Enum):
    """Kinds of notice."""

    RATE = "rate"
    EDGE_LOWER = "edge_lower"
    EDGE_UPPER = "edge_upper"
    BACKGROUND_STALE = "background_stale"
    PROCESSING = "processing"
    LINES_LOST = "lines_lost"


class Severity(enum.Enum):
    """How important a notice is; warnings go first."""

    WARNING = "warning"
    INFO = "info"


class NoticeAction(enum.Enum):
    """Action suggested by a notice; the View shows it as a button."""

    CAPTURE_BACKGROUND = "capture_background"
    USE_BACKGROUND = "use_background"
    EDIT_BAND = "edit_band"
    LOWER_RATE = "lower_rate"

    @property
    def label(self) -> str:
        """Text of the button."""
        return {
            "capture_background": "Capturar fondo…",
            "use_background": "Restar el fondo",
            "edit_band": "Editar la banda",
            "lower_rate": "Bajar la tasa",
        }[self.value]


@dataclass(frozen=True)
class Notice:
    """Persistent message of the notice bar.

    Attributes:
        kind: What it is about.
        severity: ``WARNING`` or ``INFO``.
        text: Message in Spanish.
        action: Suggested action, or ``None``.

    """

    kind: NoticeKind
    severity: Severity
    text: str
    action: NoticeAction | None = None


@dataclass(frozen=True)
class LiveStats:
    """Snapshot of the performance of the live view.

    Times are medians in ms over the window unless stated otherwise.

    Attributes:
        target_hz: Target rate.
        achieved_hz: Real rate in the window; ``None`` with fewer than two
            frames.
        hardware_limit_hz: ``1 / (L · line_time)`` of the last frame.
        processing_ms: Median of ``processed_s − read_end_s``.
        processing_p95_ms: 95th percentile of the same.
        read_wait_ms: Median of ``read_end_s − read_start_s``.
        gui_ms: Median of ``drawn_s − processed_s``: queue plus drawing.
        age_ms: Median of ``drawn_s − line_times_s[-1]``.
        coverage: Lines drawn / (lines read + skipped + lost).
        lost_lines: ``Frame.lost_lines`` added in the window.
        stale_frames: Stale frames discarded in the window.
        limit: Limiting factor; ``NONE`` unless ``below_target``.
        below_target: The real rate misses the target, with hysteresis.
        block_ms: Duration of one block of the last frame.
        edge_lower_fraction: Fraction of the valid peaks on the lower edge in
            the edge window; ``None`` without valid peaks.
        edge_upper_fraction: The same for the upper edge.
        edge_lower: The lower-edge notice is active (hysteresis).
        edge_upper: The upper-edge notice is active (hysteresis).
        background_stale: The last frame drawn had ``background_stale``.
        window_s: Length of the window.

    """

    target_hz: float
    achieved_hz: float | None = None
    hardware_limit_hz: float | None = None
    processing_ms: float | None = None
    processing_p95_ms: float | None = None
    read_wait_ms: float | None = None
    gui_ms: float | None = None
    age_ms: float | None = None
    coverage: float | None = None
    lost_lines: int = 0
    stale_frames: int = 0
    limit: RateLimit = RateLimit.NONE
    below_target: bool = False
    block_ms: float | None = None
    edge_lower_fraction: float | None = None
    edge_upper_fraction: float | None = None
    edge_lower: bool = False
    edge_upper: bool = False
    background_stale: bool = False
    window_s: float = MIN_WINDOW_S


@dataclass(frozen=True)
class _Record:
    at_s: float
    stale: bool
    n_lines: int
    skipped_lines: int
    lost_lines: int
    processing_s: float
    read_wait_s: float
    gui_s: float
    age_s: float
    block_s: float | None
    edges: EdgeSummary
    background_stale: bool


def _median_ms(values: list[float]) -> float | None:
    return float(np.median(values)) * MS_PER_S if values else None


class LiveMonitor:
    """Sliding window of the frames drawn and discarded, with hysteresis."""

    def __init__(self, target_hz: float) -> None:
        """Start with an empty window.

        Args:
            target_hz: Target rate.

        """
        self._target_hz = float(target_hz)
        self._records: deque[_Record] = deque(maxlen=_MAX_RECORDS)
        self._low_count = 0
        self._below = False
        self._edge_lower = False
        self._edge_upper = False

    @property
    def target_hz(self) -> float:
        """Target rate."""
        return self._target_hz

    @target_hz.setter
    def target_hz(self, target_hz: float) -> None:
        self._target_hz = float(target_hz)
        self._low_count = 0
        self._below = False

    @property
    def window_s(self) -> float:
        """``max(2 s, 3 / target_hz)``."""
        return max(MIN_WINDOW_S, 3.0 / self._target_hz)

    def reset(self) -> None:
        """Forget every frame and the hysteresis state."""
        self._records.clear()
        self._low_count = 0
        self._below = False
        self._edge_lower = False
        self._edge_upper = False

    def record_drawn(self, frame: LiveFrame, drawn_s: float) -> None:
        """Count a frame the View drew.

        Args:
            frame: The frame.
            drawn_s: ``perf_counter()`` after drawing.

        """
        self._records.append(self._record(frame, drawn_s, stale=False))

    def record_stale(self, frame: LiveFrame, now_s: float) -> None:
        """Count a stale frame discarded without drawing.

        Args:
            frame: The frame.
            now_s: ``perf_counter()`` when it was discarded.

        """
        self._records.append(self._record(frame, now_s, stale=True))

    @staticmethod
    def _record(frame: LiveFrame, at_s: float, *, stale: bool) -> _Record:
        timing = frame.timing
        raw = frame.frame
        times = raw.line_times_s
        block_s = None
        if raw.n_lines:
            block_s = raw.n_lines * raw.settings.line_time_us * 1e-6
        return _Record(
            at_s=at_s,
            stale=stale,
            n_lines=raw.n_lines,
            skipped_lines=frame.skipped_lines,
            lost_lines=raw.lost_lines,
            processing_s=timing.processed_s - timing.read_end_s,
            read_wait_s=timing.read_end_s - timing.read_start_s,
            gui_s=at_s - timing.processed_s,
            age_s=at_s - float(times[-1]) if times.size else float("nan"),
            block_s=block_s,
            edges=frame.edges,
            background_stale=frame.processed.background_stale,
        )

    def snapshot(self, now_s: float) -> LiveStats:
        """Summarize the window that ends at ``now_s`` and update the hysteresis.

        Args:
            now_s: Current ``perf_counter()``.

        Returns:
            The stats.

        """
        window_s = self.window_s
        records = self._records
        while records and records[0].at_s < now_s - window_s:
            records.popleft()
        drawn = [record for record in records if not record.stale]
        achieved = None
        if len(drawn) >= 2:  # noqa: PLR2004
            span = drawn[-1].at_s - drawn[0].at_s
            if span > 0:
                achieved = (len(drawn) - 1) / span
        self._update_rate_hysteresis(achieved)

        processing = [record.processing_s for record in drawn]
        last = drawn[-1] if drawn else None
        block_s = last.block_s if last is not None else None
        read_lines = sum(record.n_lines for record in records)
        total_lines = read_lines + sum(
            record.skipped_lines + record.lost_lines for record in records
        )
        drawn_lines = sum(record.n_lines for record in drawn)
        ages = [record.age_s for record in drawn if np.isfinite(record.age_s)]
        processing_ms = _median_ms(processing)
        gui_ms = _median_ms([record.gui_s for record in drawn])
        lower_fraction, upper_fraction = self._edge_fractions(drawn, now_s)
        return LiveStats(
            target_hz=self._target_hz,
            achieved_hz=achieved,
            hardware_limit_hz=1.0 / block_s if block_s else None,
            processing_ms=processing_ms,
            processing_p95_ms=(
                float(np.percentile(processing, 95)) * MS_PER_S if processing else None
            ),
            read_wait_ms=_median_ms([record.read_wait_s for record in drawn]),
            gui_ms=gui_ms,
            age_ms=_median_ms(ages),
            coverage=drawn_lines / total_lines if total_lines else None,
            lost_lines=sum(record.lost_lines for record in records),
            stale_frames=sum(1 for record in records if record.stale),
            limit=self._limit(block_s, processing_ms, gui_ms),
            below_target=self._below,
            block_ms=block_s * MS_PER_S if block_s else None,
            edge_lower_fraction=lower_fraction,
            edge_upper_fraction=upper_fraction,
            edge_lower=self._edge_lower,
            edge_upper=self._edge_upper,
            background_stale=last.background_stale if last is not None else False,
            window_s=window_s,
        )

    def _update_rate_hysteresis(self, achieved: float | None) -> None:
        if achieved is None:
            return
        target = self._target_hz
        if achieved < BELOW_TARGET_RATIO * target:
            self._low_count += 1
            if self._low_count >= LOW_SNAPSHOTS:
                self._below = True
        else:
            self._low_count = 0
            if achieved > ABOVE_TARGET_RATIO * target:
                self._below = False

    def _edge_fractions(
        self, drawn: list[_Record], now_s: float
    ) -> tuple[float | None, float | None]:
        recent = [record for record in drawn if record.at_s >= now_s - EDGE_WINDOW_S]
        if not recent and drawn:
            recent = [drawn[-1]]
        valid = sum(record.edges.valid for record in recent)
        if not valid:
            return None, None
        lower = sum(record.edges.lower for record in recent) / valid
        upper = sum(record.edges.upper for record in recent) / valid
        self._edge_lower = _hysteresis(self._edge_lower, lower)
        self._edge_upper = _hysteresis(self._edge_upper, upper)
        return lower, upper

    def _limit(
        self, block_s: float | None, processing_ms: float | None, gui_ms: float | None
    ) -> RateLimit:
        if not self._below:
            return RateLimit.NONE
        period_s = 1.0 / self._target_hz
        if block_s is not None and block_s > HARDWARE_RATIO * period_s:
            return RateLimit.HARDWARE
        if processing_ms is not None and processing_ms > (
            PROCESSING_RATIO * period_s * MS_PER_S
        ):
            return RateLimit.PROCESSING
        if gui_ms is not None and gui_ms > GUI_RATIO * period_s * MS_PER_S:
            return RateLimit.GUI
        return RateLimit.UNKNOWN


def _hysteresis(active: bool, fraction: float) -> bool:
    if active:
        return fraction >= EDGE_OFF_FRACTION
    return fraction >= EDGE_ON_FRACTION


def _hz(value: float | None) -> str:
    return format_number(value, 1) if value is not None else "—"


def _rate_notice(stats: LiveStats) -> Notice | None:
    achieved = _hz(stats.achieved_hz)
    match stats.limit:
        case RateLimit.NONE:
            return None
        case RateLimit.HARDWARE:
            text = (
                f"El line time limita la vista a {_hz(stats.hardware_limit_hz)} Hz: "
                f"un bloque cada {format_number(stats.block_ms or 0.0, 1)} ms."
            )
            return Notice(NoticeKind.RATE, Severity.INFO, text)
        case RateLimit.PROCESSING:
            text = (
                f"El procesamiento tarda {format_number(stats.processing_ms or 0.0)} "
                f"ms: se alcanzan {achieved} Hz. Baja la tasa, reduce los bins "
                "o la banda."
            )
            return Notice(
                NoticeKind.RATE, Severity.WARNING, text, NoticeAction.LOWER_RATE
            )
        case RateLimit.GUI:
            text = (
                f"Los gráficos tardan {format_number(stats.gui_ms or 0.0)} ms. "
                "Oculta gráficos o acorta la ventana de la traza."
            )
            return Notice(NoticeKind.RATE, Severity.WARNING, text)
        case _:
            text = f"La PC no alcanza {_hz(stats.target_hz)} Hz ({achieved} Hz reales)."
            return Notice(
                NoticeKind.RATE, Severity.WARNING, text, NoticeAction.LOWER_RATE
            )


def _edge_notices(
    stats: LiveStats,
    resolved: ResolvedConfig | None,
    background: BackgroundReference | None,
    background_mode: str,
) -> list[Notice]:
    notices = []
    if stats.edge_lower and stats.edge_lower_fraction is not None:
        percent = format_number(100 * stats.edge_lower_fraction)
        band = f" ({um(resolved.min_opd_nm)} µm)" if resolved is not None else ""
        text = f"El {percent} % de los picos cae en el borde inferior de la banda{band}"
        if background_mode != "none":
            text += ". Revisa el fondo o sube la OPD mínima."
            action = NoticeAction.EDIT_BAND
        elif background is not None:
            text += ": suele ser el faldón de DC. Activa la resta del fondo capturado."
            action = NoticeAction.USE_BACKGROUND
        else:
            text += (
                ": suele ser el faldón de DC. Tapa el brazo de muestra y captura el "
                "fondo, o sube la OPD mínima."
            )
            action = NoticeAction.CAPTURE_BACKGROUND
        notices.append(Notice(NoticeKind.EDGE_LOWER, Severity.WARNING, text, action))
    if stats.edge_upper and stats.edge_upper_fraction is not None:
        percent = format_number(100 * stats.edge_upper_fraction)
        band = f" ({um(resolved.max_opd_nm)} µm)" if resolved is not None else ""
        text = (
            f"El {percent} % de los picos cae en el borde superior{band}: el "
            "reflector puede estar fuera de la banda. Amplía la OPD máxima."
        )
        notices.append(
            Notice(
                NoticeKind.EDGE_UPPER, Severity.WARNING, text, NoticeAction.EDIT_BAND
            )
        )
    return notices


def build_notices(
    stats: LiveStats | None,
    *,
    resolved: ResolvedConfig | None,
    background: BackgroundReference | None,
    background_mode: str,
) -> tuple[Notice, ...]:
    """Build the notices in force, warnings first.

    Args:
        stats: Last snapshot, or ``None`` outside ``RUNNING`` (then only the
            ``resolved.warnings`` notices remain).
        resolved: Configuration in force, or ``None`` without ``Processor``.
        background: Reference background in force.
        background_mode: ``background_mode`` of the configuration in force.

    Returns:
        The notices, ordered by severity.

    """
    notices: list[Notice] = []
    if stats is not None:
        rate = _rate_notice(stats)
        if rate is not None:
            notices.append(rate)
        notices += _edge_notices(stats, resolved, background, background_mode)
        if stats.background_stale and background is not None:
            settings = background.settings
            text = (
                "El fondo se capturó con otros parámetros del sensor (en la captura: "
                f"int {settings.integration_time_us} µs, ltm {settings.line_time_us} "
                f"µs, ganancia {settings.gain}, offset {settings.offset}). Vuelve a "
                "capturarlo."
            )
            notices.append(
                Notice(
                    NoticeKind.BACKGROUND_STALE,
                    Severity.WARNING,
                    text,
                    NoticeAction.CAPTURE_BACKGROUND,
                )
            )
        if stats.lost_lines:
            text = (
                f"Se perdieron {format_number(stats.lost_lines)} líneas en los "
                f"últimos {format_number(stats.window_s, 1)} s: la PC no lee el "
                "anillo a tiempo."
            )
            notices.append(Notice(NoticeKind.LINES_LOST, Severity.INFO, text))
    if resolved is not None:
        notices += [
            Notice(
                NoticeKind.PROCESSING, Severity.WARNING, warning, NoticeAction.EDIT_BAND
            )
            for warning in resolved.warnings
        ]
    order = {Severity.WARNING: 0, Severity.INFO: 1}
    return tuple(sorted(notices, key=lambda notice: order[notice.severity]))

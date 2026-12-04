"""Tests of LiveMonitor and build_notices (Model, without Qt)."""

from dataclasses import replace

import numpy as np
import pytest

from hfoct.live_view import (
    EdgeSummary,
    FrameTiming,
    LiveFrame,
    LiveMonitor,
    LiveStats,
    NoticeAction,
    NoticeKind,
    RateLimit,
    Severity,
    build_notices,
)
from hfoct.processing import (
    BackgroundReference,
    ProcessedFrame,
    ProcessingConfig,
    Processor,
)
from hfoct.spectrometer import DEFAULT_SETTINGS, SensorSettings
from tests.live_view.conftest import make_frame, make_live


def _timed_live(  # noqa: PLR0913
    processor: Processor,
    *,
    read_start_s: float,
    read_duration_s: float = 0.001,
    processing_duration_s: float = 0.002,
    settings: SensorSettings = DEFAULT_SETTINGS,
    lost_lines: int = 0,
    skipped_lines: int = 0,
    edge_lower: int = 0,
    edge_upper: int = 0,
    valid: int = 100,
    background_stale: bool = False,
) -> LiveFrame:
    frame = make_frame(settings=settings, lost_lines=lost_lines)
    read_end_s = read_start_s + read_duration_s
    processed_s = read_end_s + processing_duration_s
    processed = processor.process(frame)
    if background_stale:
        processed = replace(processed, background_stale=True)
    return LiveFrame(
        processed=processed,
        wavelength_nm=processor.axis.wavelength_nm,
        mean_counts=np.zeros(frame.n_pixels, dtype=np.float64),
        mean_spectrum=np.zeros(processed.resolved.length_opd, dtype=np.float64),
        mean_peak_index=10,
        edges=EdgeSummary(lower=edge_lower, upper=edge_upper, valid=valid),
        skipped_lines=skipped_lines,
        timing=FrameTiming(read_start_s, read_start_s, read_end_s, processed_s),
    )


def test_window_length_and_empty_snapshot() -> None:
    """Window is max(2 s, 3 / target_hz); empty monitor returns None metrics."""
    assert LiveMonitor(20.0).window_s == pytest.approx(2.0)
    assert LiveMonitor(0.1).window_s == pytest.approx(30.0)
    stats = LiveMonitor(20.0).snapshot(10.0)
    assert stats.target_hz == 20.0
    assert stats.achieved_hz is None
    assert stats.coverage is None
    assert stats.limit is RateLimit.NONE
    assert not stats.below_target


def test_rate_coverage_and_medians(processor: Processor) -> None:
    """Snapshot computes achieved Hz, coverage, stale frames, lost lines, medians."""
    monitor = LiveMonitor(20.0)
    # 5 frames drawn every 0.05 s (20 Hz), plus 1 stale frame and skipped/lost lines.
    for i in range(5):
        t0 = 10.0 + i * 0.05
        live = _timed_live(
            processor,
            read_start_s=t0,
            read_duration_s=0.002,
            processing_duration_s=0.004,
            lost_lines=10 if i == 0 else 0,
            skipped_lines=100 if i == 1 else 0,
        )
        monitor.record_drawn(live, t0 + 0.010)  # gui_s = 4 ms
    stale = _timed_live(processor, read_start_s=10.12)
    monitor.record_stale(stale, 10.13)

    stats = monitor.snapshot(10.25)
    assert stats.achieved_hz == pytest.approx(20.0)
    assert stats.processing_ms == pytest.approx(4.0)
    assert stats.processing_p95_ms == pytest.approx(4.0)
    assert stats.read_wait_ms == pytest.approx(2.0)
    assert stats.gui_ms == pytest.approx(4.0)
    assert stats.age_ms is not None
    assert stats.stale_frames == 1
    assert stats.lost_lines == 10
    # Drawn: 5 * 100 = 500. Total: 600 read + 100 skipped + 10 lost = 710.
    assert stats.coverage == pytest.approx(500 / 710)
    assert not stats.below_target
    assert stats.limit is RateLimit.NONE


def test_rate_hysteresis(processor: Processor) -> None:
    """below_target triggers after 2 low snapshots and clears above 95%."""
    monitor = LiveMonitor(20.0)
    # 10 Hz (< 0.9 * 20 = 18 Hz)
    for i in range(5):
        live = _timed_live(processor, read_start_s=10.0 + i * 0.1)
        monitor.record_drawn(live, 10.0 + i * 0.1 + 0.005)
    first = monitor.snapshot(10.5)
    assert not first.below_target  # 1 low snapshot is not enough
    second = monitor.snapshot(10.6)
    assert second.below_target

    # Raise achieved rate to ~18.5 Hz (between 90% and 95%): stays below_target.
    monitor._records.clear()  # noqa: SLF001
    step = 1.0 / 18.5
    for i in range(5):
        t = 12.0 + i * step
        monitor.record_drawn(_timed_live(processor, read_start_s=t), t + 0.005)
    mid = monitor.snapshot(12.3)
    assert mid.below_target

    # Above 95% (20 Hz): clears.
    monitor._records.clear()  # noqa: SLF001
    for i in range(5):
        t = 14.0 + i * 0.05
        monitor.record_drawn(_timed_live(processor, read_start_s=t), t + 0.005)
    recovered = monitor.snapshot(14.3)
    assert not recovered.below_target

    # Changing target_hz or reset() clears hysteresis.
    monitor.target_hz = 10.0
    assert not monitor.snapshot(14.3).below_target
    monitor.reset()
    assert monitor.snapshot(14.3).achieved_hz is None


@pytest.mark.parametrize(
    ("settings", "proc_s", "gui_delay_s", "expected"),
    [
        # Hardware block = 100 * 1000 us = 0.1 s > 0.9 * 0.05 s -> HARDWARE
        (SensorSettings(194, 255, 100, 1000), 0.060, 0.040, RateLimit.HARDWARE),
        # Fast block (10 ms), processing = 48 ms > 0.9 * 50 ms -> PROCESSING
        (DEFAULT_SETTINGS, 0.048, 0.040, RateLimit.PROCESSING),
        # Fast block and processing, GUI = 30 ms > 0.5 * 50 ms -> GUI
        (DEFAULT_SETTINGS, 0.005, 0.030, RateLimit.GUI),
        # None of the thresholds exceeded -> UNKNOWN
        (DEFAULT_SETTINGS, 0.005, 0.005, RateLimit.UNKNOWN),
    ],
)
def test_limiting_factor_order(
    processor: Processor,
    settings: SensorSettings,
    proc_s: float,
    gui_delay_s: float,
    expected: RateLimit,
) -> None:
    """Limiting factor respects priority: HARDWARE > PROCESSING > GUI > UNKNOWN."""
    monitor = LiveMonitor(20.0)
    for i in range(4):
        t0 = 10.0 + i * 0.25  # 4 Hz << 20 Hz
        live = _timed_live(
            processor,
            read_start_s=t0,
            settings=settings,
            processing_duration_s=proc_s,
        )
        monitor.record_drawn(live, live.timing.processed_s + gui_delay_s)
    monitor.snapshot(11.0)
    stats = monitor.snapshot(11.1)
    assert stats.below_target
    assert stats.limit is expected


def test_edge_peak_hysteresis(processor: Processor) -> None:
    """Edge notices trigger at >= 10% and clear below 5% in the 1 s window."""
    monitor = LiveMonitor(20.0)
    monitor.record_drawn(
        _timed_live(processor, read_start_s=10.0, edge_lower=10, edge_upper=10),
        10.01,
    )
    s1 = monitor.snapshot(10.05)
    assert s1.edge_lower and s1.edge_upper

    # 7% stays active (>= 5% off threshold)
    monitor.record_drawn(
        _timed_live(processor, read_start_s=11.1, edge_lower=7, edge_upper=7),
        11.11,
    )
    s2 = monitor.snapshot(11.15)
    assert s2.edge_lower and s2.edge_upper

    # 4% clears (< 5%)
    monitor.record_drawn(
        _timed_live(processor, read_start_s=12.2, edge_lower=4, edge_upper=4),
        12.21,
    )
    s3 = monitor.snapshot(12.25)
    assert not s3.edge_lower and not s3.edge_upper


def test_build_notices_covers_all_kinds_and_orders_warnings_first(
    wavelength_nm: np.ndarray,
) -> None:
    """build_notices() emits RATE, EDGE, BACKGROUND_STALE, LINES_LOST, PROCESSING."""
    # Band below DC floor produces warning W2 in resolved.warnings.
    proc = Processor(wavelength_nm, ProcessingConfig(min_opd_nm=1000.0, length_opd=256))
    background = BackgroundReference.from_lines(
        make_frame().lines, settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    stats = LiveStats(
        target_hz=20.0,
        achieved_hz=12.0,
        hardware_limit_hz=10.0,
        block_ms=100.0,
        processing_ms=25.0,
        gui_ms=12.0,
        lost_lines=20,
        limit=RateLimit.PROCESSING,
        below_target=True,
        edge_lower_fraction=0.5,
        edge_upper_fraction=0.2,
        edge_lower=True,
        edge_upper=True,
        background_stale=True,
        window_s=2.0,
    )

    # 1) No background captured -> CAPTURE_BACKGROUND on EDGE_LOWER.
    notices = build_notices(
        stats, resolved=proc.resolved, background=None, background_mode="none"
    )
    kinds = [n.kind for n in notices]
    assert NoticeKind.RATE in kinds
    assert NoticeKind.EDGE_LOWER in kinds
    assert NoticeKind.EDGE_UPPER in kinds
    assert NoticeKind.LINES_LOST in kinds
    assert NoticeKind.PROCESSING in kinds
    assert NoticeKind.BACKGROUND_STALE not in kinds
    # Warnings before INFO (LINES_LOST is INFO).
    assert notices[-1].kind is NoticeKind.LINES_LOST
    assert notices[-1].severity is Severity.INFO
    edge_lower = next(n for n in notices if n.kind is NoticeKind.EDGE_LOWER)
    assert edge_lower.action is NoticeAction.CAPTURE_BACKGROUND

    # 2) Background available with mode "none" -> USE_BACKGROUND.
    notices_avail = build_notices(
        stats, resolved=proc.resolved, background=background, background_mode="none"
    )
    edge_avail = next(n for n in notices_avail if n.kind is NoticeKind.EDGE_LOWER)
    assert edge_avail.action is NoticeAction.USE_BACKGROUND
    assert any(n.kind is NoticeKind.BACKGROUND_STALE for n in notices_avail)

    # 3) Subtraction active -> EDIT_BAND.
    notices_ref = build_notices(
        stats,
        resolved=proc.resolved,
        background=background,
        background_mode="reference",
    )
    edge_ref = next(n for n in notices_ref if n.kind is NoticeKind.EDGE_LOWER)
    assert edge_ref.action is NoticeAction.EDIT_BAND

    # Outside RUNNING (stats=None): only resolved.warnings remain.
    idle_notices = build_notices(
        None, resolved=proc.resolved, background=background, background_mode="reference"
    )
    assert all(n.kind is NoticeKind.PROCESSING for n in idle_notices)


@pytest.mark.parametrize(
    ("limit", "expected_action"),
    [
        (RateLimit.HARDWARE, None),
        (RateLimit.PROCESSING, NoticeAction.LOWER_RATE),
        (RateLimit.GUI, None),
        (RateLimit.UNKNOWN, NoticeAction.LOWER_RATE),
    ],
)
def test_rate_notice_variants(
    limit: RateLimit, expected_action: NoticeAction | None
) -> None:
    """Every RateLimit produces its notice with the expected action."""
    stats = LiveStats(
        target_hz=20.0,
        achieved_hz=10.0,
        hardware_limit_hz=10.0,
        block_ms=100.0,
        processing_ms=55.0,
        gui_ms=30.0,
        limit=limit,
        below_target=True,
    )
    notices = build_notices(
        stats, resolved=None, background=None, background_mode="none"
    )
    assert len(notices) == 1
    assert notices[0].kind is NoticeKind.RATE
    assert notices[0].action is expected_action


def test_make_live_frame_handles_empty_frame(processor: Processor) -> None:
    """make_live_frame() handles a 0-line frame without raising."""
    empty = make_frame(n_lines=0)
    processed: ProcessedFrame = processor.process(empty)
    live = make_live(processor, empty)
    assert live.n_lines == 0
    assert live.mean_peak_index == -1
    assert np.all(np.isnan(live.mean_counts))
    assert np.all(np.isnan(live.mean_spectrum))
    assert live.edges == EdgeSummary.of(processed)

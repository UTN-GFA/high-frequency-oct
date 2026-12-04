"""Tests of PeakTraceBuffer and YRangeTracker (Model, without Qt)."""

import numpy as np
import pytest

from hfoct.live_view.buffers import (
    GAP_FACTOR,
    SHRINK_DELAY_S,
    PeakTraceBuffer,
    YRangeTracker,
)


def test_peak_trace_cuts_on_gap_and_token_change() -> None:
    """A gap > 1.5·T or a token change inserts a NaN cut; consecutive frames do not."""
    buf = PeakTraceBuffer(capacity=100)
    t_period = 0.001
    t1 = np.array([1.000, 1.001, 1.002])
    opd1 = np.array([200.0, 201.0, 202.0])
    edge1 = np.array([False, False, False])
    token_a = object()
    token_b = object()

    # Empty append is a no-op.
    buf.append(
        np.empty(0),
        np.empty(0),
        np.empty(0, dtype=bool),
        line_period_s=t_period,
        token=token_a,
    )
    assert len(buf) == 0

    buf.append(t1, opd1, edge1, line_period_s=t_period, token=token_a)
    assert len(buf) == 3

    # Consecutive frame (1.003 - 1.002 = 1.0 * T <= 1.5 * T), same token -> no cut.
    t2 = np.array([1.003, 1.004])
    buf.append(
        t2,
        np.array([203.0, 204.0]),
        np.array([False, False]),
        line_period_s=t_period,
        token=token_a,
    )
    assert len(buf) == 5

    # Gap > 1.5 * T -> inserts 1 NaN cut.
    t3 = np.array([1.004 + GAP_FACTOR * t_period + 0.001, 1.007])
    buf.append(
        t3,
        np.array([205.0, 206.0]),
        np.array([False, True]),
        line_period_s=t_period,
        token=token_a,
    )
    assert len(buf) == 8
    win = buf.window(window_s=10.0)
    assert np.isnan(win.opd_nm[5])
    assert win.marks_s == ()

    # Token change -> inserts 1 NaN cut and a mark at t4[0].
    t4 = np.array([1.008, 1.009])
    buf.append(
        t4,
        np.array([207.0, 208.0]),
        np.array([False, False]),
        line_period_s=t_period,
        token=token_b,
    )
    win = buf.window(window_s=10.0)
    assert len(win.marks_s) == 1
    assert win.marks_s[0] == pytest.approx(1.008 - 1.009)
    assert np.isnan(win.opd_nm[8])
    # Edge peak goes to edge_opd_nm and becomes NaN in main opd_nm.
    assert np.isnan(win.opd_nm[7])
    assert win.edge_opd_nm[7] == 206.0


def test_peak_trace_window_and_capacity_rollover() -> None:
    """window() slices the trailing window; capacity bounds stored points and marks."""
    with pytest.raises(ValueError, match="capacity"):
        PeakTraceBuffer(capacity=1)

    buf = PeakTraceBuffer(capacity=5)
    t_a = np.arange(4, dtype=np.float64)
    buf.append(
        t_a, np.full(4, 100.0), np.zeros(4, dtype=bool), line_period_s=1.0, token="a"
    )
    # Token change at t=4 adds cut + 4 points -> total 9 > capacity 5, keeps newest 5.
    t_b = np.arange(4, 8, dtype=np.float64)
    buf.append(
        t_b, np.full(4, 200.0), np.zeros(4, dtype=bool), line_period_s=1.0, token="b"
    )
    assert len(buf) == 5

    # Only last 2 seconds: t=5, 6, 7 relative to 7 -> [-2, -1, 0].
    win = buf.window(window_s=2.0)
    np.testing.assert_allclose(win.t_s, [-2.0, -1.0, 0.0])

    # Mark at t=4 is pruned once oldest stored is >= 4.5 (or kept if >= oldest).
    buf.append(
        np.arange(8, 15, dtype=np.float64),
        np.full(7, 300.0),
        np.zeros(7, dtype=bool),
        line_period_s=1.0,
        token="b",
    )
    assert len(buf) == 5
    assert buf.window(window_s=20.0).marks_s == ()


def test_peak_trace_time_backwards_and_clear() -> None:
    """Time going backwards clears history; clear() resets buffer and marks."""
    buf = PeakTraceBuffer(capacity=20)
    buf.append(
        np.array([10.0, 11.0]),
        np.array([1.0, 2.0]),
        np.array([False, False]),
        line_period_s=1.0,
    )
    buf.append(
        np.array([5.0, 6.0]),
        np.array([3.0, 4.0]),
        np.array([False, False]),
        line_period_s=1.0,
    )
    assert len(buf) == 2
    buf.clear()
    assert len(buf) == 0
    assert buf.window(5.0).t_s.size == 0


def test_yrange_tracker_grows_fast_and_shrinks_slowly() -> None:
    """Range grows immediately on overflow and shrinks only after 1 s below 50%."""
    tracker = YRangeTracker()
    assert tracker.range is None
    assert tracker.update(np.nan, np.nan, 0.0) is None

    # Constant data gets a non-zero span.
    r0 = tracker.update(5.0, 5.0, 0.0)
    assert r0 is not None and r0[0] < 5.0 < r0[1]

    # Larger span expands immediately.
    r1 = tracker.update(0.0, 100.0, 0.1)
    assert r1 is not None and r1[0] < 0.0 and r1[1] > 100.0

    # Data inside [0, 60] still use the middle -> does not shrink even after 2 s.
    assert tracker.update(0.0, 60.0, 0.2) is None
    assert tracker.update(0.0, 60.0, 2.5) is None

    # Data strictly in lower half (< 50%): waits SHRINK_DELAY_S before shrinking.
    assert tracker.update(0.0, 10.0, 3.0) is None
    assert tracker.update(0.0, 10.0, 3.0 + SHRINK_DELAY_S - 0.1) is None
    shrunk = tracker.update(0.0, 10.0, 3.0 + SHRINK_DELAY_S)
    assert shrunk is not None and shrunk[1] < 20.0

    tracker.reset()
    assert tracker.range is None

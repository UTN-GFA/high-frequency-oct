"""Tests of LineClock: minimum-latency anchor, times by line index and gaps (A6)."""

import numpy as np
import pytest

from hfoct.spectrometer import DEFAULT_SETTINGS, SensorSettings
from hfoct.spectrometer.timing import (
    MAX_POLL_S,
    SYSTEM_CLOCK,
    LineClock,
    frame_timeout_s,
)

T = 100e-6
L = 100
BLOCK = L * T
ANCHOR = 12.5


def test_no_anchor_before_the_first_observation() -> None:
    """Times cannot be built before poll() saw a block."""
    clock = LineClock(T, L)
    assert clock.anchor_s is None
    assert clock.observations == 0
    with pytest.raises(RuntimeError):
        clock.line_end_times_s(0, L)


def test_observations_without_blocks_are_ignored() -> None:
    """An observation with m = 0 says nothing about the anchor."""
    clock = LineClock(T, L)
    assert clock.observe(0, 50.0) is False
    assert clock.anchor_s is None


def test_anchor_is_the_minimum_latency_bound() -> None:
    """The anchor is min(d_j − m_j·L·T): the observation with least latency wins."""
    clock = LineClock(T, L)
    latencies = {1: 3e-3, 2: 1e-3, 3: 2e-3, 7: 5e-3}
    for acquired, latency in latencies.items():
        clock.observe(acquired, ANCHOR + acquired * BLOCK + latency)
    assert clock.anchor_s == pytest.approx(ANCHOR + 1e-3, abs=1e-12)
    assert clock.observations == len(latencies)


def test_observe_reports_whether_the_anchor_improved() -> None:
    """A later, slower observation does not move the anchor."""
    clock = LineClock(T, L)
    assert clock.observe(1, ANCHOR + BLOCK + 2e-3)
    assert clock.observe(2, ANCHOR + 2 * BLOCK + 1e-3)
    assert not clock.observe(3, ANCHOR + 3 * BLOCK + 4e-3)


def test_line_times_are_the_end_of_each_period() -> None:
    """t(n) = â + (n + 1)·T, float64."""
    clock = LineClock(T, L)
    clock.observe(1, ANCHOR + BLOCK)
    times = clock.line_end_times_s(0, L)
    assert times.dtype == np.float64
    assert times.shape == (L,)
    np.testing.assert_allclose(
        times, ANCHOR + (np.arange(L) + 1) * T, rtol=0, atol=1e-12
    )
    # The last line of block 0 ends exactly when block 0 completes.
    assert times[-1] == pytest.approx(ANCHOR + BLOCK, abs=1e-12)


def test_gaps_are_dated_by_index() -> None:
    """Lines after lost blocks keep their own time, not the time of the read."""
    clock = LineClock(T, L)
    clock.observe(10, ANCHOR + 10 * BLOCK)
    before = clock.line_end_times_s(2 * L, L)
    after = clock.line_end_times_s(7 * L, L)
    assert after[0] - before[-1] == pytest.approx((5 * L - L + 1) * T, abs=1e-12)


def test_for_settings_uses_the_line_time() -> None:
    """T = ltm · 1e-6."""
    clock = LineClock.for_settings(SensorSettings(187, 255, 40, 50), L)
    assert clock.line_period_s == pytest.approx(50e-6)
    assert clock.lines_per_frame == L


@pytest.mark.parametrize(("period", "lines"), [(0.0, L), (-1.0, L), (T, 0)])
def test_invalid_construction(period: float, lines: int) -> None:
    """The period must be positive and L at least 1."""
    with pytest.raises(ValueError, match="must be"):
        LineClock(period, lines)


def test_frame_timeout_derives_from_the_line_time() -> None:
    """frame_timeout_s = max(1 s, 3 · L · ltm)."""
    assert frame_timeout_s(DEFAULT_SETTINGS, L) == 1.0
    slow = SensorSettings(187, 255, 90, 65_535)
    assert frame_timeout_s(slow, L) == pytest.approx(3 * L * 65_535e-6)


def test_lock_discipline_constant() -> None:
    """poll() never waits more than 0.1 s with the driver lock held."""
    assert MAX_POLL_S == 0.1


def test_system_clock_is_monotonic() -> None:
    """The host clock never goes back, and sleep(0) returns at once."""
    first = SYSTEM_CLOCK.now()
    SYSTEM_CLOCK.sleep(0)
    assert SYSTEM_CLOCK.now() >= first

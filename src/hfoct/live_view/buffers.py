"""History kept by the plots, and the vertical autoscale (A6, A7), without Qt."""

from dataclasses import dataclass

import numpy as np

MAX_TRACE_POINTS = 400_000
"""Capacity of the peak trace: 60 s at 60 Hz × 100 lines."""
GAP_FACTOR = 1.5
"""A gap longer than this many line periods between frames cuts the line."""
SHRINK_FRACTION = 0.5
"""The autoscale shrinks only if the data stay below this fraction of the range."""
SHRINK_DELAY_S = 1.0
"""How long the data must stay small before the autoscale shrinks."""
_MARGIN = 0.05


@dataclass(frozen=True, eq=False)
class TraceWindow:
    """What the trace plot draws, relative to the newest point.

    Attributes:
        t_s: Time of each point minus the newest, in s (≤ 0).
        opd_nm: Main series; ``NaN`` at the cuts and at the edge peaks.
        edge_opd_nm: Edge peaks only; ``NaN`` elsewhere.
        marks_s: Times, relative to the newest point, where the processing
            configuration changed.

    """

    t_s: np.ndarray
    opd_nm: np.ndarray
    edge_opd_nm: np.ndarray
    marks_s: tuple[float, ...]


class PeakTraceBuffer:
    """Pairs (t, OPD) of every line drawn, with ``NaN`` cuts between frames.

    A linear buffer with slack: points are appended at the end and, when it
    fills up, the newest ``capacity`` points are moved to the front. So the
    data are always contiguous and a window is a slice.
    """

    def __init__(self, capacity: int = MAX_TRACE_POINTS) -> None:
        """Create an empty buffer.

        Args:
            capacity: Points kept, ≥ 2.

        """
        if capacity < 2:  # noqa: PLR2004
            msg = f"capacity must be ≥ 2, got {capacity}"
            raise ValueError(msg)
        self._capacity = capacity
        size = capacity + max(capacity // 2, 1)
        self._t = np.empty(size, dtype=np.float64)
        self._opd = np.empty(size, dtype=np.float64)
        self._edge = np.empty(size, dtype=bool)
        self._start = 0
        self._end = 0
        self._last_token: object = None
        self._marks: list[float] = []

    @property
    def capacity(self) -> int:
        """Most points kept."""
        return self._capacity

    def __len__(self) -> int:
        """Return the points kept, cuts included."""
        return self._end - self._start

    def clear(self) -> None:
        """Forget every point and mark."""
        self._start = self._end = 0
        self._last_token = None
        self._marks.clear()

    def append(
        self,
        times_s: np.ndarray,
        opd_nm: np.ndarray,
        edge: np.ndarray,
        *,
        line_period_s: float,
        token: object = None,
    ) -> None:
        """Add the peaks of one frame.

        Args:
            times_s: Time of each line, increasing.
            opd_nm: Peak of each line; ``NaN`` for lines without a peak.
            edge: Whether each peak is on the edge of the band.
            line_period_s: Line period of the frame, for the cut criterion.
            token: Identity of the processing configuration (``resolved``). A
                change cuts the line and adds a mark.

        """
        n = times_s.size
        if n == 0:
            return
        cut = False
        if len(self):
            last_t = self._t[self._end - 1]
            if times_s[0] <= last_t:
                # Time went back (should not happen): start again.
                self.clear()
            else:
                gap = times_s[0] - last_t > GAP_FACTOR * line_period_s
                changed = token is not self._last_token
                if changed:
                    self._marks.append(float(times_s[0]))
                cut = gap or changed
        self._last_token = token
        if cut:
            self._write(
                np.array([(self._t[self._end - 1] + times_s[0]) / 2]),
                np.array([np.nan]),
                np.array([False]),
            )
        self._write(
            np.asarray(times_s, dtype=np.float64),
            np.asarray(opd_nm, dtype=np.float64),
            np.asarray(edge, dtype=bool),
        )

    def _write(self, t: np.ndarray, opd: np.ndarray, edge: np.ndarray) -> None:
        n = t.size
        if n >= self._capacity:
            t, opd, edge = (
                t[-self._capacity :],
                opd[-self._capacity :],
                edge[-self._capacity :],
            )
            n = self._capacity
            self._start = self._end = 0
        if self._end + n > self._t.size:
            keep = min(len(self), self._capacity - n)
            src = slice(self._end - keep, self._end)
            for array in (self._t, self._opd, self._edge):
                array[:keep] = array[src]
            self._start, self._end = 0, keep
        dst = slice(self._end, self._end + n)
        self._t[dst] = t
        self._opd[dst] = opd
        self._edge[dst] = edge
        self._end += n
        if len(self) > self._capacity:
            self._start = self._end - self._capacity
        oldest = self._t[self._start]
        self._marks = [mark for mark in self._marks if mark >= oldest]

    def window(self, window_s: float) -> TraceWindow:
        """Return the points of the last ``window_s`` seconds.

        Args:
            window_s: Length of the window.

        Returns:
            Copies relative to the newest point; empty without data.

        """
        if not len(self):
            empty = np.empty(0)
            return TraceWindow(empty, empty, empty, ())
        t = self._t[self._start : self._end]
        newest = t[-1]
        first = int(np.searchsorted(t, newest - window_s, side="left"))
        lo = self._start + first
        t_rel = self._t[lo : self._end] - newest
        opd = self._opd[lo : self._end]
        edge = self._edge[lo : self._end]
        marks = tuple(
            mark - newest for mark in self._marks if mark >= newest - window_s
        )
        return TraceWindow(
            t_s=t_rel,
            opd_nm=np.where(edge, np.nan, opd),
            edge_opd_nm=np.where(edge, opd, np.nan),
            marks_s=marks,
        )


class YRangeTracker:
    """Vertical autoscale that grows at once and shrinks slowly (A7).

    The range grows as soon as the data exceed it, and shrinks only when the
    maximum stays below half of the range for a second, so it does not jump
    with every frame.
    """

    def __init__(self) -> None:
        """Start without a range."""
        self._range: tuple[float, float] | None = None
        self._small_since: float | None = None

    @property
    def range(self) -> tuple[float, float] | None:
        """Current range, or ``None`` before the first data."""
        return self._range

    def reset(self) -> None:
        """Forget the range."""
        self._range = None
        self._small_since = None

    def update(
        self, low: float, high: float, now_s: float
    ) -> tuple[float, float] | None:
        """Take the extent of new data and return the range to show.

        Args:
            low: Minimum of the data.
            high: Maximum of the data.
            now_s: Current time, in s.

        Returns:
            The new range if it changed; ``None`` if it stays.

        """
        if not (np.isfinite(low) and np.isfinite(high)):
            return None
        if high <= low:
            pad = max(abs(high), 1.0) * _MARGIN
            low, high = low - pad, high + pad
        span = high - low
        wanted = (low - _MARGIN * span, high + _MARGIN * span)
        current = self._range
        if current is None or low < current[0] or high > current[1]:
            self._range = (
                wanted
                if current is None
                else (min(current[0], wanted[0]), max(current[1], wanted[1]))
            )
            self._small_since = None
            return self._range
        middle = current[0] + SHRINK_FRACTION * (current[1] - current[0])
        if low <= middle <= high:  # the data still use half of the range
            self._small_since = None
            return None
        if self._small_since is None:
            self._small_since = now_s
            return None
        if now_s - self._small_since >= SHRINK_DELAY_S:
            self._range = wanted
            self._small_since = None
            return self._range
        return None

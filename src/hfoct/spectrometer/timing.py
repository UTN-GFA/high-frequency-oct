"""Clocks and the reconstruction of line times (A6).

The hardware does not time-stamp lines. The internal trigger produces one line
every ``ltm`` (Manual Cobra §2.3, ``ats``), so the end of the period of line
``n`` of a stream is modelled from its index::

    t(n) = â + (n + 1) · T        â = min_j ( d_j − m_j · L · T )

where ``d_j`` is the clock reading taken as soon as ``poll()`` sees that the
count of complete blocks grew to ``m_j``. Each observation is an upper bound
of the anchor, so the minimum is the tightest one; its error is the smallest
observed latency.
"""

import time
from typing import Protocol

import numpy as np

from hfoct.spectrometer.settings import US_PER_S, SensorSettings

# Lock discipline (SDS, "Pautas de implementación"): the driver lock is held
# at most this long while waiting for a block, so preemption and cancellation
# are noticed in less than 0.1 s.
MAX_POLL_S = 0.1
# frame_timeout_s = max(1 s, 3 · L · ltm) (SDS, "Pautas de implementación").
MIN_FRAME_TIMEOUT_S = 1.0
FRAME_TIMEOUT_BLOCKS = 3


class Clock(Protocol):
    """Monotonic clock in seconds, with the matching ``sleep``.

    The hardware driver uses :class:`SystemClock` (``time.perf_counter``); the
    simulator accepts a :class:`~hfoct.spectrometer.simulation.VirtualClock`
    so tests do not depend on real time.
    """

    def now(self) -> float:
        """Return the current time in seconds."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait ``seconds`` on this clock."""
        ...


class SystemClock:
    """The host clock: ``time.perf_counter()`` and ``time.sleep()``."""

    def now(self) -> float:
        """Return ``time.perf_counter()``.

        Returns:
            Seconds on the monotonic high resolution host clock.

        """
        return time.perf_counter()

    def sleep(self, seconds: float) -> None:
        """Sleep on the host clock; non-positive values return at once.

        Args:
            seconds: Time to wait.

        """
        if seconds > 0:
            time.sleep(seconds)


SYSTEM_CLOCK = SystemClock()


def frame_timeout_s(settings: SensorSettings, lines_per_frame: int) -> float:
    """Return the default time to wait for one block.

    Args:
        settings: Sensor settings in force.
        lines_per_frame: Lines per block (``L``).

    Returns:
        ``max(1 s, 3 · L · ltm)``, in seconds.

    """
    return max(
        MIN_FRAME_TIMEOUT_S,
        FRAME_TIMEOUT_BLOCKS * settings.block_period_s(lines_per_frame),
    )


class LineClock:
    """Anchor of one stream and the end time of each of its lines (A6).

    A stream restart creates a new ``LineClock``. Frames already delivered are
    not corrected when the anchor improves, because they are immutable.

    Attributes:
        line_period_s: Line period ``T`` in seconds (``ltm · 1e-6``).
        lines_per_frame: Lines per block (``L``).

    """

    def __init__(self, line_period_s: float, lines_per_frame: int) -> None:
        """Create a clock without observations.

        Args:
            line_period_s: Line period ``T`` in seconds.
            lines_per_frame: Lines per block (``L``).

        Raises:
            ValueError: If the period is not positive or ``L`` is less than 1.

        """
        if not line_period_s > 0:
            msg = f"line_period_s must be > 0, got {line_period_s}"
            raise ValueError(msg)
        if lines_per_frame < 1:
            msg = f"lines_per_frame must be >= 1, got {lines_per_frame}"
            raise ValueError(msg)
        self.line_period_s = float(line_period_s)
        self.lines_per_frame = int(lines_per_frame)
        self._block_period_s = self.line_period_s * self.lines_per_frame
        self._anchor_s: float | None = None
        self._observations = 0

    @classmethod
    def for_settings(
        cls, settings: SensorSettings, lines_per_frame: int
    ) -> "LineClock":
        """Create the clock of a stream that runs with ``settings``.

        Args:
            settings: Sensor settings of the stream.
            lines_per_frame: Lines per block (``L``).

        Returns:
            A clock with ``T = line_time_us · 1e-6``.

        """
        return cls(settings.line_time_us / US_PER_S, lines_per_frame)

    @property
    def anchor_s(self) -> float | None:
        """Estimated start of line 0, or ``None`` before the first observation."""
        return self._anchor_s

    @property
    def observations(self) -> int:
        """Number of observations recorded so far."""
        return self._observations

    def observe(self, acquired_frames: int, observed_at_s: float) -> bool:
        """Record that ``acquired_frames`` blocks were complete at ``observed_at_s``.

        Args:
            acquired_frames: Complete blocks since the stream started (``m``).
                Observations with ``m <= 0`` carry no information and are
                ignored.
            observed_at_s: Clock reading taken right after seeing ``m``.

        Returns:
            Whether the anchor improved.

        """
        if acquired_frames <= 0:
            return False
        self._observations += 1
        candidate = observed_at_s - acquired_frames * self._block_period_s
        if self._anchor_s is None or candidate < self._anchor_s:
            self._anchor_s = candidate
            return True
        return False

    def line_end_times_s(self, first_line: int, n_lines: int) -> np.ndarray:
        """Return the end of the period of lines ``first_line … first_line + n − 1``.

        Args:
            first_line: Index of the first line since the stream started.
            n_lines: Number of consecutive lines.

        Returns:
            ``â + (n + 1) · T`` for each line, ``float64`` of shape
            ``(n_lines,)``.

        Raises:
            RuntimeError: If there is no observation yet.

        """
        if self._anchor_s is None:
            msg = "LineClock has no observation yet"
            raise RuntimeError(msg)
        indices = np.arange(first_line + 1, first_line + n_lines + 1, dtype=np.float64)
        return self._anchor_s + indices * self.line_period_s

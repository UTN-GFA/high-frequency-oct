"""Rhythm of the cycle (A1) and the background capture (A5), without Qt."""

import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from hfoct.processing import BackgroundReference
from hfoct.spectrometer import Frame, SensorSettings

Clock = Callable[[], float]


class Pacer:
    """Turns of the cycle without catching up: ``turn_k+1 = start_k + period``.

    A cycle starts at its turn or, if late, at once; a late cycle never
    causes a burst. The clock is injectable for the tests.
    """

    def __init__(self, period_s: float, clock: Clock = time.perf_counter) -> None:
        """Create the pacer; the first turn is now.

        Args:
            period_s: ``1 / refresh_rate_hz``, > 0.
            clock: Source of the current time, in seconds.

        """
        self._clock = clock
        self._period_s = 0.0
        self._last_start_s: float | None = None
        self.period_s = period_s
        self._due_s = clock()

    @property
    def period_s(self) -> float:
        """Time between turns.

        A change moves the next turn to ``last start + new period``, so a
        faster rate does not wait for the turn of the slower one.
        """
        return self._period_s

    @period_s.setter
    def period_s(self, period_s: float) -> None:
        if not period_s > 0:
            msg = f"period_s must be > 0, got {period_s!r}"
            raise ValueError(msg)
        self._period_s = float(period_s)
        if self._last_start_s is not None:
            self._due_s = self._last_start_s + self._period_s

    @property
    def due_s(self) -> float:
        """Turn of the next cycle."""
        return self._due_s

    def reset(self) -> None:
        """Make the next turn now."""
        self._due_s = self._clock()
        self._last_start_s = None

    def wait_s(self) -> float:
        """Return how long until the next turn; 0 if it already came.

        Returns:
            Seconds, ≥ 0.

        """
        return max(0.0, self._due_s - self._clock())

    def begin(self) -> float:
        """Start a cycle: ``start = max(turn, now)`` and the next turn.

        Returns:
            The start of this cycle.

        """
        start = max(self._due_s, self._clock())
        self._last_start_s = start
        self._due_s = start + self._period_s
        return start


@dataclass(frozen=True)
class CaptureProgress:
    """Progress of a background capture.

    Attributes:
        done: Blocks captured.
        total: Blocks to capture.
        restarted: The capture started again because the sensor settings
            changed.

    """

    done: int
    total: int
    restarted: bool = False


class BackgroundCapture:
    """Accumulates the lines of the next ``n_blocks`` frames (A5).

    Every frame must have the settings of the first; if they change, the
    capture starts again from that frame.
    """

    def __init__(self, n_blocks: int) -> None:
        """Start an empty capture.

        Args:
            n_blocks: Frames to average, ≥ 1.

        """
        if n_blocks < 1:
            msg = f"n_blocks must be ≥ 1, got {n_blocks}"
            raise ValueError(msg)
        self._total = n_blocks
        self._lines: list[np.ndarray] = []
        self._settings: SensorSettings | None = None

    @property
    def total(self) -> int:
        """Frames to capture."""
        return self._total

    @property
    def done(self) -> bool:
        """Whether every frame was captured."""
        return len(self._lines) >= self._total

    def add(self, frame: Frame) -> CaptureProgress:
        """Keep the lines of a frame.

        Args:
            frame: Frame read in the normal cycle.

        Returns:
            The progress; ``restarted`` if the settings changed.

        """
        restarted = False
        if self._settings is not None and frame.settings != self._settings:
            self._lines.clear()
            restarted = True
        if not self._lines:
            self._settings = frame.settings
        if frame.n_lines:
            self._lines.append(frame.lines)
        return CaptureProgress(len(self._lines), self._total, restarted)

    def build(
        self, *, camera_id: str, n_pixels: int | None = None
    ) -> BackgroundReference:
        """Average the captured lines.

        Args:
            camera_id: Spectrometer the lines come from.
            n_pixels: Expected pixels per line.

        Returns:
            The background.

        Raises:
            ProcessingInputError: If there are no lines, or they do not have
                ``n_pixels`` pixels.
            RuntimeError: If no frame was added.

        """
        if self._settings is None:
            msg = "no frame was captured"
            raise RuntimeError(msg)
        return BackgroundReference.from_lines(
            np.stack(self._lines),
            settings=self._settings,
            camera_id=camera_id,
            n_pixels=n_pixels,
        )

"""Qt helpers of the acquisition tests: a gated simulator and a live-view holder."""

import threading
import time
from typing import Any

from hfoct.spectrometer import SimulatedDriver, SpectrometerSession
from tests.spectrometer.qt_helpers import WAIT_MS

ACQUISITION_SIGNALS = (
    "stateChanged",
    "configChanged",
    "planChanged",
    "progressChanged",
    "takeFinished",
    "promptRequested",
    "warningIssued",
    "finished",
    "presetsChanged",
    "dataRootChanged",
    "errorOccurred",
)


class GatedDriver(SimulatedDriver):
    """Simulator that can hold a read until the test opens a gate.

    ``hold_at(n)`` makes the first ``poll`` after the ``n``-th call to
    ``start_acquisition`` (counted from that moment) wait for ``gate``, so the
    measurement thread is stopped inside a known take.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Create the simulator without any hold."""
        super().__init__(*args, **kwargs)
        self.gate = threading.Event()
        self.waiting = threading.Event()
        self._starts = 0
        self._hold_at: int | None = None

    def hold_at(self, starts: int) -> None:
        """Hold the read that follows the ``starts``-th acquisition start."""
        self.gate.clear()
        self.waiting.clear()
        self._starts = 0
        self._hold_at = starts

    def start_acquisition(self, buffer_frames: int) -> int:
        """Count the starts, then start."""
        self._starts += 1
        return super().start_acquisition(buffer_frames)

    def poll(self, timeout_s: float) -> int:
        """Wait for the gate once the hold is reached, then poll."""
        if self._hold_at is not None and self._starts >= self._hold_at:
            self.waiting.set()
            self.gate.wait(WAIT_MS / 1000)
            self._hold_at = None
        return super().poll(timeout_s)


class LiveHolder:
    """Holds a preemptible ``live_view`` reservation, like the live view.

    It records the preemption and releases only when ``release`` is set.
    """

    def __init__(self, spectrometer: SpectrometerSession) -> None:
        """Reserve in a thread and wait there."""
        self.reserved = threading.Event()
        self.preempted = threading.Event()
        self.release = threading.Event()
        self._spectrometer = spectrometer
        self._thread = threading.Thread(target=self._hold, daemon=True)
        self._thread.start()
        assert self.reserved.wait(WAIT_MS / 1000)

    def _hold(self) -> None:
        with self._spectrometer.reserve("live_view", preemptible=True) as live:
            self.reserved.set()
            deadline = time.monotonic() + WAIT_MS / 1000
            while not live.preemption_requested and time.monotonic() < deadline:
                time.sleep(0.002)
            if live.preemption_requested:
                self.preempted.set()
            self.release.wait(WAIT_MS / 1000)

    def join(self) -> None:
        """Release and wait for the thread."""
        self.release.set()
        self._thread.join(WAIT_MS / 1000)

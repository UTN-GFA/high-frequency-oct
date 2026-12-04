"""Tests of the Pacer with a virtual clock, and of the background capture."""

import numpy as np
import pytest

from hfoct.live_view import BackgroundCapture, CaptureProgress, Pacer
from hfoct.processing import ProcessingInputError
from hfoct.spectrometer import DEFAULT_SETTINGS, SensorSettings
from tests.live_view.conftest import make_frame


class Clock:
    """Manual clock in seconds."""

    def __init__(self) -> None:
        """Start at 100 s."""
        self.now = 100.0

    def __call__(self) -> float:
        """Return the current time."""
        return self.now


def test_turns_without_catching_up() -> None:
    """turn_k+1 = start_k + period; a late cycle starts at once, without bursts."""
    clock = Clock()
    pacer = Pacer(0.05, clock)
    assert pacer.wait_s() == 0
    assert pacer.begin() == 100.0
    assert pacer.wait_s() == pytest.approx(0.05)
    clock.now = 100.05
    assert pacer.begin() == pytest.approx(100.05)
    clock.now = 100.4  # very late: starts now, next turn one period later
    assert pacer.begin() == pytest.approx(100.4)
    assert pacer.due_s == pytest.approx(100.45)
    clock.now = 100.41
    assert pacer.wait_s() == pytest.approx(0.04)


def test_rate_change_applies_from_the_last_start() -> None:
    """A faster rate does not wait for the turn of the slower one."""
    clock = Clock()
    pacer = Pacer(10.0, clock)  # 0.1 Hz
    pacer.begin()
    clock.now = 100.2
    assert pacer.wait_s() == pytest.approx(9.8)
    pacer.period_s = 0.05
    assert pacer.wait_s() == 0
    with pytest.raises(ValueError, match="period_s"):
        pacer.period_s = 0


def test_reset() -> None:
    """reset() makes the next turn now."""
    clock = Clock()
    pacer = Pacer(1.0, clock)
    pacer.begin()
    pacer.reset()
    assert pacer.wait_s() == 0


def test_capture_averages_the_blocks() -> None:
    """N frames give a background of N · L lines with the first settings."""
    capture = BackgroundCapture(3)
    frames = [make_frame(seed=i, t0_s=100.0 + i) for i in range(3)]
    progress = [capture.add(frame) for frame in frames]
    assert progress == [
        CaptureProgress(1, 3),
        CaptureProgress(2, 3),
        CaptureProgress(3, 3),
    ]
    assert capture.done
    reference = capture.build(camera_id="sim", n_pixels=2048)
    assert reference.n_lines == 300
    assert reference.settings == DEFAULT_SETTINGS
    expected = np.concatenate([f.lines for f in frames]).mean(axis=0)
    np.testing.assert_allclose(reference.counts, expected)


def test_capture_restarts_when_settings_change() -> None:
    """A frame with other settings restarts the capture from it."""
    capture = BackgroundCapture(2)
    other = SensorSettings(150, 255, 80, 100)
    capture.add(make_frame())
    progress = capture.add(make_frame(settings=other))
    assert progress == CaptureProgress(1, 2, restarted=True)
    capture.add(make_frame(settings=other, seed=3))
    assert capture.build(camera_id="sim").settings == other


def test_capture_errors() -> None:
    """Empty captures and wrong pixel counts raise."""
    with pytest.raises(ValueError, match="n_blocks"):
        BackgroundCapture(0)
    capture = BackgroundCapture(1)
    with pytest.raises(RuntimeError):
        capture.build(camera_id="sim")
    capture.add(make_frame())
    with pytest.raises(ProcessingInputError):
        capture.build(camera_id="sim", n_pixels=1024)

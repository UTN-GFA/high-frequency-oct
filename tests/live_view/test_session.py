"""Tests of LiveViewSession with pytest-qt and the simulator.

States, credits, the preemption (also at 0.1 Hz and without credits) and the
resume, stale frames after ``set_config``, the background capture and
``shutdown()``.
"""

import threading
import time
from dataclasses import replace

import pytest
from pytestqt.qtbot import QtBot

from hfoct.live_view import (
    CaptureProgress,
    LiveViewConfigError,
    LiveViewError,
    LiveViewSession,
)
from hfoct.live_view.worker import MAX_IN_FLIGHT
from hfoct.processing import ProcessingConfig, ProcessingSession
from hfoct.spectrometer import SensorSettings, SpectrometerSession
from tests.live_view.conftest import Viewer, wait_state
from tests.spectrometer.helpers import Worker
from tests.spectrometer.qt_helpers import WAIT_MS, SignalLog

State = LiveViewSession.State
Reason = LiveViewSession.PauseReason
PREEMPTION_LIMIT_S = 0.2
LIVE_SIGNALS = (
    "stateChanged",
    "configChanged",
    "frameReady",
    "statsChanged",
    "noticesChanged",
    "captureChanged",
    "errorOccurred",
)


def wait_frames(qtbot: QtBot, viewer: Viewer, n: int) -> None:
    """Wait until the viewer received ``n`` frames in total."""
    qtbot.waitUntil(lambda: len(viewer.frames) >= n, timeout=WAIT_MS)


def measure_preemption(
    spectrometer: SpectrometerSession, release: threading.Event
) -> Worker:
    """Reserve as a measurement in another thread; return the grant delay."""

    def acquire() -> float:
        started = time.perf_counter()
        with spectrometer.reserve("acquisition", preemptible=False, timeout_s=3.0):
            granted = time.perf_counter() - started
            release.wait(5.0)
        return granted

    return Worker(acquire)


# -- states --------------------------------------------------------------------------


def test_start_runs_and_emits_frames(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """start() goes through STARTING to RUNNING; frames carry the resolved in force."""
    log = SignalLog(live, ("stateChanged",))
    live.start()
    wait_state(qtbot, live, State.RUNNING)
    wait_frames(qtbot, viewer, 5)
    assert log.values("stateChanged")[:2] == [State.STARTING, State.RUNNING]
    assert live.spectrometer.owner == "live_view"
    frame = viewer.frames[-1]
    assert frame.resolved is live.processing.resolved
    assert frame.mean_spectrum.shape == (512,)
    assert live.last_frame is frame
    assert live.pause_reason is None


def test_stop_releases(qtbot: QtBot, live: LiveViewSession, viewer: Viewer) -> None:
    """stop() goes through STOPPING to IDLE and frees the spectrometer."""
    live.start()
    wait_frames(qtbot, viewer, 2)
    live.stop()
    assert live.state is State.STOPPING
    wait_state(qtbot, live, State.IDLE)
    assert live.spectrometer.owner is None
    assert live.stats is None


def test_stats_snapshot(qtbot: QtBot, live: LiveViewSession, viewer: Viewer) -> None:
    """While running, statsChanged reports the rate and the times."""
    live.set_refresh_rate(10.0)
    live.start()
    qtbot.waitUntil(
        lambda: live.stats is not None and live.stats.achieved_hz is not None,
        timeout=WAIT_MS,
    )
    stats = live.stats
    assert stats.target_hz == 10.0
    assert 5.0 < stats.achieved_hz < 12.0
    assert stats.processing_ms is not None
    assert stats.coverage is not None
    assert 0 < stats.coverage <= 1


def test_start_disconnected_pauses_and_resumes(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """Without spectrometer the view waits in PAUSED and resumes on connecting."""
    spectrometer = live.spectrometer
    spectrometer.disconnect_camera()
    qtbot.waitUntil(
        lambda: spectrometer.state is SpectrometerSession.State.DISCONNECTED,
        timeout=WAIT_MS,
    )
    live.start()
    assert live.state is State.PAUSED
    # Without axis the processing has no Processor, but the spectrometer is
    # checked first.
    assert live.pause_reason is Reason.DISCONNECTED
    assert live.pause_text == "Esperando el espectrómetro"
    spectrometer.connect_camera("sim")
    wait_state(qtbot, live, State.RUNNING)
    wait_frames(qtbot, viewer, 1)


def test_no_processor_pauses_and_resumes(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """processorChanged(None) pauses with NO_PROCESSOR; a new Processor resumes."""
    processing = live.processing
    live.start()
    wait_frames(qtbot, viewer, 1)
    processing.set_wavelength_axis(None)
    wait_state(qtbot, live, State.PAUSED)
    assert live.pause_reason is Reason.NO_PROCESSOR
    qtbot.waitUntil(lambda: live.spectrometer.owner is None, timeout=WAIT_MS)
    processing.set_wavelength_axis(live.spectrometer.info.wavelength_nm)
    wait_state(qtbot, live, State.RUNNING)


def test_stop_in_pause_goes_idle(qtbot: QtBot, live: LiveViewSession) -> None:
    """stop() in PAUSED goes to IDLE at once."""
    live.processing.set_wavelength_axis(None)
    live.start()
    assert live.state is State.PAUSED
    live.stop()
    assert live.state is State.IDLE
    assert live.pause_reason is None


def test_set_refresh_rate_validates(live: LiveViewSession) -> None:
    """Rates outside 0.1–60 Hz raise LiveViewConfigError."""
    with pytest.raises(LiveViewConfigError):
        live.set_refresh_rate(0.0)
    with pytest.raises(LiveViewConfigError):
        live.set_refresh_rate(61.0)
    live.set_refresh_rate(30)
    assert live.config.refresh_rate_hz == 30.0


def test_start_on_connect(
    qtbot: QtBot, spectrometer: SpectrometerSession, processing: ProcessingSession
) -> None:
    """With start_on_connect, connecting the spectrometer starts the view."""
    from hfoct.live_view import LiveViewConfig  # noqa: PLC0415

    spectrometer.disconnect_camera()
    qtbot.waitUntil(
        lambda: spectrometer.state is SpectrometerSession.State.DISCONNECTED,
        timeout=WAIT_MS,
    )
    session = LiveViewSession(
        spectrometer, processing, LiveViewConfig(start_on_connect=True)
    )
    try:
        Viewer(session)
        spectrometer.connect_camera("sim")
        wait_state(qtbot, session, State.RUNNING)
    finally:
        session.shutdown()


# -- credits -------------------------------------------------------------------------


def test_credits_bound_the_frames_in_flight(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """Without acknowledgements the worker emits at most MAX_IN_FLIGHT frames."""
    viewer.hold = True
    live.set_refresh_rate(60.0)
    live.start()
    wait_frames(qtbot, viewer, MAX_IN_FLIGHT)
    qtbot.wait(300)
    assert len(viewer.frames) == MAX_IN_FLIGHT
    viewer.hold = False
    live.acknowledge_frame(viewer.frames[0], time.perf_counter())
    wait_frames(qtbot, viewer, MAX_IN_FLIGHT + 2)


# -- preemption ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rate_hz", "hold"),
    [(20.0, False), (0.1, False), (20.0, True)],
    ids=["20Hz", "0.1Hz", "sin-creditos"],
)
def test_preemption_releases_fast_and_resumes(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer, rate_hz: float, hold: bool
) -> None:
    """A non-preemptible reservation gets the spectrometer in ≤ 0.2 s.

    At 0.1 Hz the worker waits 10 s for its next turn, and without credits
    it does not read at all: the request must reach it anyway. After the
    release, the view resumes by itself.
    """
    viewer.hold = hold
    live.set_refresh_rate(rate_hz)
    live.start()
    wait_frames(qtbot, viewer, MAX_IN_FLIGHT if hold else 1)
    qtbot.wait(150)  # the worker is now waiting for its turn or a credit
    release = threading.Event()
    measurement = measure_preemption(live.spectrometer, release)
    qtbot.waitUntil(lambda: live.state is State.PAUSED, timeout=WAIT_MS)
    assert live.pause_reason is Reason.PREEMPTED
    assert live.pause_text == "Pausada: medición en curso"
    release.set()
    granted_s = measurement.result()
    assert granted_s <= PREEMPTION_LIMIT_S
    viewer.hold = False
    n_before = len(viewer.frames)
    wait_state(qtbot, live, State.RUNNING)
    wait_frames(qtbot, viewer, n_before + 1)


def test_preemption_with_a_blocked_interface_thread(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """The release does not wait for the interface thread to process events."""
    live.set_refresh_rate(0.1)
    live.start()
    wait_frames(qtbot, viewer, 1)
    release = threading.Event()
    measurement = measure_preemption(live.spectrometer, release)
    # Block the interface thread while the measurement asks for the device.
    time.sleep(0.5)
    assert live.spectrometer.owner == "acquisition"
    release.set()
    assert measurement.result() <= PREEMPTION_LIMIT_S
    wait_state(qtbot, live, State.RUNNING)


def test_busy_device_pauses_until_released(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """Starting while a measurement holds the device waits in PAUSED."""
    release = threading.Event()
    measurement = measure_preemption(live.spectrometer, release)
    qtbot.waitUntil(lambda: live.spectrometer.owner == "acquisition", timeout=WAIT_MS)
    live.start()
    assert live.state is State.PAUSED
    assert live.pause_reason is Reason.DEVICE_BUSY
    assert live.pause_text == "Pausada: medición en curso"
    release.set()
    measurement.wait()
    wait_state(qtbot, live, State.RUNNING)
    wait_frames(qtbot, viewer, 1)


def test_disconnect_preempts_the_view(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """Disconnecting preempts the view; it waits for the next connection."""
    live.start()
    wait_frames(qtbot, viewer, 1)
    live.spectrometer.disconnect_camera()
    qtbot.waitUntil(
        lambda: live.state is State.PAUSED and live.pause_reason is Reason.DISCONNECTED,
        timeout=WAIT_MS,
    )
    live.spectrometer.connect_camera("sim")
    wait_state(qtbot, live, State.RUNNING)


# -- stale frames --------------------------------------------------------------------


def test_stale_frames_are_discarded(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """After set_config, frames with the old resolved never reach the View."""
    processing = live.processing
    live.set_refresh_rate(60.0)
    live.start()
    wait_frames(qtbot, viewer, 3)
    for length in (256, 300, 400, 512, 640):
        processing.set_config(replace(processing.config, length_opd=length))
        resolved = processing.resolved
        n_before = len(viewer.frames)
        qtbot.waitUntil(lambda: len(viewer.frames) > n_before + 1, timeout=WAIT_MS)  # noqa: B023
        for frame in viewer.frames[n_before:]:
            assert frame.resolved is resolved
            assert frame.mean_spectrum.shape == (length,)
    qtbot.waitUntil(
        lambda: live.stats is not None and live.stats.stale_frames >= 0,
        timeout=WAIT_MS,
    )


def test_stale_frame_returns_its_credit(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """A stale frame is counted and its credit returned, so the cycle goes on."""
    processing = live.processing
    viewer.hold = True
    live.start()
    wait_frames(qtbot, viewer, MAX_IN_FLIGHT)
    # Both credits are held; the worker waits. Change the config and return
    # them: the frames in flight are stale, the cycle must not stall.
    processing.set_config(replace(processing.config, length_opd=256))
    viewer.hold = False
    for frame in list(viewer.frames):
        live.acknowledge_frame(frame, time.perf_counter())
    n_before = len(viewer.frames)
    wait_frames(qtbot, viewer, n_before + 3)
    assert all(
        frame.resolved is processing.resolved for frame in viewer.frames[n_before:]
    )


# -- background ------------------------------------------------------------------------


class CallOrder:
    """Records the order of set_background and set_config of a session."""

    def __init__(self, processing: ProcessingSession) -> None:
        """Wrap the two methods of ``processing``."""
        self.calls: list[str] = []
        set_background, set_config = processing.set_background, processing.set_config

        def background(reference: object) -> None:
            self.calls.append("set_background")
            set_background(reference)

        def config(value: ProcessingConfig) -> None:
            self.calls.append(f"set_config({value.background_mode})")
            set_config(value)

        processing.set_background = background  # type: ignore[method-assign]
        processing.set_config = config  # type: ignore[method-assign]


def test_capture_background_and_activate(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """The capture averages n blocks, then set_background → set_config(reference)."""
    processing = live.processing
    order = CallOrder(processing)
    log = SignalLog(live, ("captureChanged",))
    assert not live.editor.background_available
    live.start()
    wait_frames(qtbot, viewer, 1)
    live.capture_background(3)
    assert live.capture == CaptureProgress(0, 3)
    qtbot.waitUntil(lambda: processing.background is not None, timeout=WAIT_MS)
    assert processing.background.n_lines == 300
    assert processing.background.camera_id == "sim"
    assert processing.config.background_mode == "reference"
    assert order.calls == ["set_background", "set_config(reference)"]
    assert live.editor.background_available
    progress = log.values("captureChanged")
    assert progress[-1] is None
    assert [p.done for p in progress[:-1]] == [0, 0, 1, 2, 3][: len(progress) - 1]
    assert live.config.capture_blocks == 3


def test_capture_without_activate(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """With activate=False the background is set and the mode stays."""
    processing = live.processing
    live.start()
    wait_frames(qtbot, viewer, 1)
    live.capture_background(1, activate=False)
    qtbot.waitUntil(lambda: processing.background is not None, timeout=WAIT_MS)
    assert processing.config.background_mode == "none"
    live.clear_background()
    assert processing.background is None


def test_capture_requires_running(live: LiveViewSession) -> None:
    """capture_background() outside RUNNING raises LiveViewError."""
    with pytest.raises(LiveViewError):
        live.capture_background()


def test_capture_validates_blocks(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """Out-of-range blocks raise LiveViewConfigError."""
    live.start()
    wait_state(qtbot, live, State.RUNNING)
    with pytest.raises(LiveViewConfigError):
        live.capture_background(0)
    with pytest.raises(LiveViewConfigError):
        live.capture_background(101)


def test_cancel_capture_keeps_the_background(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """cancel_capture() and stop() leave the background in force unchanged."""
    processing = live.processing
    live.set_refresh_rate(1.0)
    live.start()
    wait_frames(qtbot, viewer, 1)
    live.capture_background(50)
    live.cancel_capture()
    assert live.capture is None
    live.capture_background(50)
    live.stop()
    assert live.capture is None
    wait_state(qtbot, live, State.IDLE)
    qtbot.wait(100)
    assert processing.background is None


def test_capture_restarts_when_settings_change(
    qtbot: QtBot, live: LiveViewSession, viewer: Viewer
) -> None:
    """A panel request during the capture restarts it with the new settings."""
    processing = live.processing
    log = SignalLog(live, ("captureChanged",))
    live.set_refresh_rate(10.0)
    live.start()
    wait_frames(qtbot, viewer, 1)
    live.capture_background(4)
    qtbot.waitUntil(
        lambda: live.capture is not None and live.capture.done >= 1, timeout=WAIT_MS
    )
    new = SensorSettings(150, 255, 80, 100)
    live.spectrometer.request_settings(new)
    qtbot.waitUntil(lambda: processing.background is not None, timeout=WAIT_MS)
    assert processing.background.settings == new
    assert any(p is not None and p.restarted for p in log.values("captureChanged"))


# -- shutdown ------------------------------------------------------------------------


def test_shutdown_while_reading(
    qtbot: QtBot, spectrometer: SpectrometerSession, processing: ProcessingSession
) -> None:
    """shutdown() during the cycle releases and the view never resumes."""
    session = LiveViewSession(spectrometer, processing)
    viewer = Viewer(session)
    session.start()
    wait_frames(qtbot, viewer, 2)
    started = time.perf_counter()
    session.shutdown(timeout_s=2.0)
    assert time.perf_counter() - started < 1.0
    assert session.state is State.IDLE
    assert spectrometer.owner is None
    # A later release of another owner must not resume it.
    with spectrometer.controller.reserve("acquisition"):
        pass
    qtbot.wait(200)
    assert session.state is State.IDLE
    with pytest.raises(RuntimeError):
        session.start()
    session.shutdown()  # idempotent


def test_shutdown_in_pause(
    qtbot: QtBot, spectrometer: SpectrometerSession, processing: ProcessingSession
) -> None:
    """shutdown() while preempted does not resume when the owner releases."""
    session = LiveViewSession(spectrometer, processing)
    viewer = Viewer(session)
    session.start()
    wait_frames(qtbot, viewer, 1)
    release = threading.Event()
    measurement = measure_preemption(spectrometer, release)
    wait_state(qtbot, session, State.PAUSED)
    session.shutdown(timeout_s=2.0)
    assert session.state is State.IDLE
    release.set()
    measurement.wait()
    qtbot.wait(300)
    assert session.state is State.IDLE
    assert spectrometer.owner is None

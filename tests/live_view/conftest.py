"""Fixtures of the live view tests: fonts, synthetic frames and live sessions.

The ``offscreen`` platform finds no fonts on Windows and draws the text as
boxes; ``QT_QPA_FONTDIR`` points it to the system fonts. It must be set before
Qt starts, so it is set at collection time.
"""

import gc
import os
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QObject, Slot
from pytestqt.qtbot import QtBot

from hfoct.live_view import LiveViewConfig, LiveViewSession
from hfoct.live_view.frames import FrameTiming, LiveFrame, make_live_frame
from hfoct.processing import ProcessingConfig, ProcessingSession, Processor
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    Frame,
    SensorSettings,
    SimulatedDriver,
    SimulationModel,
    SpectrometerSession,
)
from tests.spectrometer.qt_helpers import WAIT_MS, connect_session

_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
if _FONT_DIR.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONT_DIR))

L = 100
"""Lines per block of the simulator."""


@pytest.fixture(autouse=True)
def collect_in_main_thread() -> Iterator[None]:
    """Run the cyclic garbage collector only in the interface thread.

    pyqtgraph items live in reference cycles; if the collector frees them in
    a worker thread, Qt crashes (access violation). The Application does the
    same with ``pyqtgraph.util.garbage_collector.GarbageCollector``.
    """
    gc.collect()
    gc.disable()
    yield
    gc.enable()
    gc.collect()


# -- synthetic frames (Model tests, without Qt sessions) -----------------------------


@pytest.fixture(scope="session")
def wavelength_nm() -> np.ndarray:
    """λ axis of the simulator, read-only."""
    wavelength = SimulationModel().wavelength_nm()
    wavelength.flags.writeable = False
    return wavelength


@pytest.fixture(scope="session")
def processor(wavelength_nm: np.ndarray) -> Processor:
    """Processor with a small band, so the tests are fast."""
    return Processor(wavelength_nm, ProcessingConfig(length_opd=256))


def make_frame(  # noqa: PLR0913
    n_lines: int = L,
    *,
    t0_s: float = 100.0,
    settings: SensorSettings = DEFAULT_SETTINGS,
    lost_lines: int = 0,
    sequence: int = 0,
    seed: int = 0,
) -> Frame:
    """A frame of the simulated signal, with consecutive line times."""
    model = SimulationModel(noise_counts=2.0)
    period_s = settings.line_time_us * 1e-6
    times = t0_s + period_s * np.arange(1, n_lines + 1, dtype=np.float64)
    lines = model.counts(
        times,
        integration_time_us=settings.integration_time_us,
        bit_depth=settings.bit_depth,
        rng=np.random.default_rng(seed),
    )
    return Frame(
        lines=np.ascontiguousarray(lines),
        line_times_s=times,
        settings=settings,
        lost_lines=lost_lines,
        sequence=sequence,
    )


def make_live(
    processor: Processor,
    frame: Frame | None = None,
    *,
    skipped_lines: int = 0,
    timing: FrameTiming | None = None,
) -> LiveFrame:
    """Process a frame into a LiveFrame with plausible timing."""
    frame = make_frame() if frame is None else frame
    now = time.perf_counter()
    timing = timing or FrameTiming(now, now, now + 0.001, now + 0.002)
    return make_live_frame(
        processor.process(frame),
        processor.axis.wavelength_nm,
        skipped_lines=skipped_lines,
        timing=timing,
    )


# -- live sessions on the simulator --------------------------------------------------


class Viewer(QObject):
    """Stands in for the View: receives frameReady and acknowledges.

    With ``hold`` it keeps the credits, as a View that never finishes drawing.
    """

    def __init__(self, session: LiveViewSession) -> None:
        """Connect to the frames of ``session``."""
        super().__init__()
        self.frames: list[LiveFrame] = []
        self.hold = False
        self._session = session
        session.frameReady.connect(self.receive)

    @Slot(object)
    def receive(self, frame: LiveFrame) -> None:
        """Record the frame and return its credit unless holding."""
        self.frames.append(frame)
        if not self.hold:
            self._session.acknowledge_frame(frame, time.perf_counter())


@pytest.fixture
def spectrometer(qtbot: QtBot) -> Iterator[SpectrometerSession]:
    """A spectrometer session connected to the simulator (real clock)."""
    session = SpectrometerSession(SimulatedDriver(seed=1))
    connect_session(qtbot, session)
    yield session
    session.shutdown(timeout_s=1.0)


@pytest.fixture
def processing(spectrometer: SpectrometerSession) -> ProcessingSession:
    """Processing of the simulator axis, with a small band."""
    return ProcessingSession(spectrometer, ProcessingConfig(length_opd=512))


@pytest.fixture
def live(
    spectrometer: SpectrometerSession, processing: ProcessingSession
) -> Iterator[LiveViewSession]:
    """A live view session at 20 Hz; shut down at the end."""
    session = LiveViewSession(spectrometer, processing, LiveViewConfig())
    yield session
    session.shutdown(timeout_s=2.0)


@pytest.fixture
def viewer(live: LiveViewSession) -> Viewer:
    """A View stand-in that acknowledges every frame."""
    return Viewer(live)


def wait_state(qtbot: QtBot, session: LiveViewSession, state: object) -> None:
    """Wait until the session reaches ``state``."""
    qtbot.waitUntil(lambda: session.state is state, timeout=WAIT_MS)

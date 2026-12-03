"""Tests of ProcessingSession with pytest-qt.

The ``NO_AXIS`` and ``READY`` states, the S1–S4 fallbacks (including the start
with ``background_mode="reference"``), ``preview()`` applying nothing, and the
order of the signals: ``backgroundChanged``, ``configChanged``,
``processorChanged``, ``stateChanged`` and ``errorOccurred``.
"""

import numpy as np
import pytest
from pytestqt.qtbot import QtBot

from hfoct.processing import (
    BackgroundReference,
    ProcessingConfig,
    ProcessingConfigError,
    ProcessingInputError,
    ProcessingSession,
    Processor,
)
from hfoct.processing.session import (
    BACKGROUND_CLEARED_MESSAGE,
    BAND_RESET_MESSAGE,
)
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    SimulatedDriver,
    SpectrometerInfo,
    SpectrometerSession,
    VirtualClock,
)
from tests.spectrometer.qt_helpers import WAIT_MS, Emitter, SignalLog, connect_session

State = ProcessingSession.State
SIGNALS = (
    "backgroundChanged",
    "configChanged",
    "processorChanged",
    "stateChanged",
    "errorOccurred",
)
# A band that fits the real axis (OPD limit 6.81 mm) but not the wide one.
BAND = ProcessingConfig(min_opd_nm=1.0e6, max_opd_nm=5.0e6, length_opd=512)
# 700–1000 nm on 2048 pixels: the OPD limit drops to about 1.7 mm.
WIDE_AXIS_NM = np.linspace(700.0, 1000.0, 2048)


def make_info(wavelength_nm: np.ndarray, camera_id: str = "sim") -> SpectrometerInfo:
    """A SpectrometerInfo with the given axis."""
    wavelength = np.array(wavelength_nm, dtype=np.float64)
    return SpectrometerInfo(
        camera_id=camera_id,
        model="prueba",
        n_pixels=wavelength.size,
        wavelength_nm=wavelength,
        calibration=(0.0, 1.0),
        calibration_source="prueba",
        calibration_date=None,
        lines_per_frame=100,
        bits_per_pixel=12,
        grabber_serial=None,
        max_read_lines=1000,
    )


def make_background(
    n_pixels: int = 2048, camera_id: str = "sim"
) -> BackgroundReference:
    """A flat background of ``n_pixels`` values."""
    return BackgroundReference.from_lines(
        np.full((4, n_pixels), 600.0), settings=DEFAULT_SETTINGS, camera_id=camera_id
    )


@pytest.fixture
def session(qtbot: QtBot) -> ProcessingSession:
    """A session without spectrometer, in NO_AXIS."""
    return ProcessingSession()


@pytest.fixture
def ready(session: ProcessingSession, wavelength_nm: np.ndarray) -> ProcessingSession:
    """The session with the real axis, in READY."""
    session.set_wavelength_axis(wavelength_nm)
    return session


@pytest.fixture
def log(session: ProcessingSession) -> SignalLog:
    """The signals of the session, created after the fixtures that use it."""
    return SignalLog(session, SIGNALS)


# -- states ---------------------------------------------------------------------------


def test_starts_without_axis(session: ProcessingSession) -> None:
    """NO_AXIS: no Processor, no derived values, the default configuration."""
    assert session.state is State.NO_AXIS
    assert session.processor is None
    assert session.resolved is None
    assert session.background is None
    assert session.config == ProcessingConfig()
    assert session.preview(ProcessingConfig()) is None
    assert session.error_message == ""


def test_axis_builds_the_processor(
    qtbot: QtBot, session: ProcessingSession, log: SignalLog, wavelength_nm: np.ndarray
) -> None:
    """NO_AXIS → READY: processorChanged, then stateChanged."""
    session.set_wavelength_axis(wavelength_nm)
    assert session.state is State.READY
    processor = session.processor
    assert isinstance(processor, Processor)
    assert session.resolved is processor.resolved
    np.testing.assert_array_equal(processor.axis.wavelength_nm, wavelength_nm)
    assert log.names() == ["processorChanged", "stateChanged"]
    assert log.values("processorChanged") == [processor]
    assert log.values("stateChanged") == [State.READY]


def test_no_axis_again(
    ready: ProcessingSession, log: SignalLog, wavelength_nm: np.ndarray
) -> None:
    """READY → NO_AXIS with None; a new axis rebuilds."""
    ready.set_wavelength_axis(None)
    assert ready.state is State.NO_AXIS
    assert log.names() == ["processorChanged", "stateChanged"]
    assert log.values("processorChanged") == [None]
    ready.set_wavelength_axis(wavelength_nm)
    assert ready.state is State.READY
    assert log.values("stateChanged") == [State.NO_AXIS, State.READY]


def test_set_config_in_ready(ready: ProcessingSession, log: SignalLog) -> None:
    """The configChanged signal comes before processorChanged; READY stays."""
    old = ready.processor
    ready.set_config(BAND)
    assert ready.config == BAND
    assert ready.processor is not old
    assert ready.processor.config == BAND
    assert ready.resolved.length_opd == 512
    assert log.names() == ["configChanged", "processorChanged"]
    assert log.values("configChanged") == [BAND]
    assert log.values("processorChanged") == [ready.processor]


def test_set_config_equal_does_nothing(
    ready: ProcessingSession, log: SignalLog
) -> None:
    """An equal configuration neither rebuilds nor emits."""
    old = ready.processor
    ready.set_config(ProcessingConfig())
    assert ready.processor is old
    assert log.names() == []


def test_set_config_in_no_axis(
    session: ProcessingSession, log: SignalLog, wavelength_nm: np.ndarray
) -> None:
    """Without an axis only the configuration changes; the axis then uses it."""
    session.set_config(BAND)
    assert session.config == BAND
    assert session.processor is None
    assert log.names() == ["configChanged"]
    session.set_wavelength_axis(wavelength_nm)
    assert session.processor.config == BAND


def test_s3_invalid_config_changes_nothing(
    ready: ProcessingSession, log: SignalLog
) -> None:
    """S3: an invalid configuration raises and nothing changes."""
    old = ready.processor
    too_far = ProcessingConfig(max_opd_nm=10.0e6)  # C5
    with pytest.raises(ProcessingConfigError) as excinfo:
        ready.set_config(too_far)
    assert excinfo.value.field == "max_opd_nm"
    with pytest.raises(ProcessingConfigError) as excinfo:
        ready.set_config(ProcessingConfig(background_mode="reference"))  # C9
    assert excinfo.value.field == "background_mode"
    with pytest.raises(TypeError):
        ready.set_config({"length_opd": 4})  # type: ignore[arg-type]
    assert ready.processor is old
    assert ready.config == ProcessingConfig()
    assert log.names() == []


def test_s3_c9_without_axis(session: ProcessingSession) -> None:
    """C9 is checked without an axis too: there is no background to use."""
    with pytest.raises(ProcessingConfigError):
        session.set_config(ProcessingConfig(background_mode="reference"))
    assert session.config == ProcessingConfig()


def test_preview_applies_nothing(ready: ProcessingSession, log: SignalLog) -> None:
    """preview() resolves against the axis and changes nothing."""
    old_processor, old_config = ready.processor, ready.config
    resolved = ready.preview(BAND)
    assert resolved.length_opd == 512
    assert resolved.min_opd_nm == BAND.min_opd_nm
    assert resolved.max_opd_limit_nm == pytest.approx(6.8131e6, rel=1e-4)
    # C9 is not checked: the background does not change the band.
    assert ready.preview(ProcessingConfig(background_mode="reference")) is not None
    with pytest.raises(ProcessingConfigError):
        ready.preview(ProcessingConfig(max_opd_nm=10.0e6))
    assert ready.processor is old_processor
    assert ready.config is old_config
    assert log.names() == []


def test_reset_band(ready: ProcessingSession) -> None:
    """reset_band() keeps everything but the band."""
    ready.set_config(BAND)
    ready.reset_band()
    assert ready.config == ProcessingConfig(length_opd=512)


# -- S1 and S2 ------------------------------------------------------------------------


def test_s1_band_reset_for_a_new_axis(ready: ProcessingSession, log: SignalLog) -> None:
    """S1: a band beyond the new axis is reset, with a message."""
    ready.set_config(BAND)
    log.entries.clear()
    ready.set_wavelength_axis(WIDE_AXIS_NM)
    assert ready.state is State.READY
    assert ready.config == ProcessingConfig(length_opd=512)
    assert ready.processor.config == ready.config
    assert log.names() == ["configChanged", "processorChanged", "errorOccurred"]
    assert log.values("errorOccurred") == [BAND_RESET_MESSAGE]
    assert ready.error_message == BAND_RESET_MESSAGE


def test_s2_degenerate_axis(ready: ProcessingSession, log: SignalLog) -> None:
    """S2: an unusable axis leaves no Processor."""
    ready.set_wavelength_axis(WIDE_AXIS_NM[::-1])  # decreasing: E1
    assert ready.state is State.NO_AXIS
    assert ready.processor is None
    assert log.names() == ["processorChanged", "stateChanged", "errorOccurred"]
    assert "eje" in log.values("errorOccurred")[0]
    assert ready.preview(ProcessingConfig()) is None


def test_s2_when_not_even_the_full_band_fits(
    session: ProcessingSession, log: SignalLog, wavelength_nm: np.ndarray
) -> None:
    """S2: the DC floor above the OPD limit leaves no valid band."""
    session.set_config(ProcessingConfig(dc_rejection_factor=1000.0))
    session.set_wavelength_axis(wavelength_nm)
    assert session.state is State.NO_AXIS
    assert session.config == ProcessingConfig(dc_rejection_factor=1000.0)
    assert log.names() == ["configChanged", "errorOccurred"]


# -- background and S4 ----------------------------------------------------------------


def test_background_in_reference_mode(ready: ProcessingSession, log: SignalLog) -> None:
    """With "reference", a new background rebuilds the Processor."""
    background = make_background()
    ready.set_background(background)
    assert ready.background is background
    assert log.names() == ["backgroundChanged"]  # mode "none": no rebuild
    ready.set_config(ProcessingConfig(background_mode="reference"))
    assert ready.processor.background is background
    second = make_background()
    log.entries.clear()
    ready.set_background(second)
    assert ready.processor.background is second
    assert log.names() == ["backgroundChanged", "processorChanged"]


def test_background_of_another_length(ready: ProcessingSession) -> None:
    """A background that does not match the axis is refused."""
    with pytest.raises(ProcessingInputError):
        ready.set_background(make_background(n_pixels=1024))
    with pytest.raises(TypeError):
        ready.set_background(np.zeros(2048))  # type: ignore[arg-type]
    assert ready.background is None


def test_s4_clearing_the_background_in_reference_mode(
    ready: ProcessingSession, log: SignalLog
) -> None:
    """S4: backgroundChanged, configChanged, processorChanged, errorOccurred."""
    ready.set_background(make_background())
    ready.set_config(ProcessingConfig(background_mode="reference"))
    log.entries.clear()
    ready.set_background(None)
    assert ready.background is None
    assert ready.config == ProcessingConfig(background_mode="none")
    assert ready.processor.config == ready.config
    assert log.names() == [
        "backgroundChanged",
        "configChanged",
        "processorChanged",
        "errorOccurred",
    ]
    assert log.values("backgroundChanged") == [None]
    assert log.values("errorOccurred") == [BACKGROUND_CLEARED_MESSAGE]


def test_clearing_the_background_in_other_modes(
    ready: ProcessingSession, log: SignalLog
) -> None:
    """Without "reference", clearing only emits backgroundChanged."""
    ready.set_background(make_background())
    ready.set_background(None)
    assert log.names() == ["backgroundChanged", "backgroundChanged"]
    ready.set_background(None)  # nothing to clear
    assert len(log.names()) == 2


def test_s4_new_device(qtbot: QtBot, wavelength_nm: np.ndarray) -> None:
    """S4: a background of another camera is cleared when it connects."""
    spectrometer = Emitter()
    session = ProcessingSession(spectrometer)
    log = SignalLog(session, SIGNALS)
    spectrometer.set_info(make_info(wavelength_nm, "sim"))
    session.set_background(make_background(camera_id="sim"))
    session.set_config(ProcessingConfig(background_mode="reference"))
    spectrometer.set_info(None)  # disconnecting keeps the background
    assert session.state is State.NO_AXIS
    assert session.background is not None
    spectrometer.set_info(make_info(wavelength_nm, "sim"))  # the same device
    assert session.processor.background is session.background
    log.entries.clear()
    spectrometer.set_info(make_info(wavelength_nm, "img0"))
    assert session.background is None
    assert session.config.background_mode == "none"
    assert log.names() == [
        "backgroundChanged",
        "configChanged",
        "processorChanged",
        "errorOccurred",
    ]
    assert log.values("errorOccurred") == [BACKGROUND_CLEARED_MESSAGE]


def test_s4_at_start(qtbot: QtBot) -> None:
    """S4 at start: "reference" without a persisted background becomes "none"."""
    session = ProcessingSession(config=ProcessingConfig(background_mode="reference"))
    assert session.config == ProcessingConfig(background_mode="none")
    assert session.error_message == BACKGROUND_CLEARED_MESSAGE
    with qtbot.waitSignal(session.errorOccurred, timeout=WAIT_MS) as blocker:
        pass  # emitted once the event loop runs, after the receivers connect
    assert blocker.args == [BACKGROUND_CLEARED_MESSAGE]


# -- with SpectrometerSession ----------------------------------------------------------


def test_follows_the_spectrometer_session(qtbot: QtBot) -> None:
    """The infoChanged of the I/O thread is handled in the interface thread."""
    driver = SimulatedDriver(clock=VirtualClock(100.0), seed=1)
    spectrometer = SpectrometerSession(driver)
    try:
        session = ProcessingSession(spectrometer)
        log = SignalLog(session, SIGNALS)
        connect_session(qtbot, spectrometer)
        qtbot.waitUntil(lambda: session.state is State.READY, timeout=WAIT_MS)
        np.testing.assert_array_equal(
            session.processor.axis.wavelength_nm, spectrometer.info.wavelength_nm
        )
        assert log.all_in_main_thread()
        # A session created while connected starts READY.
        assert ProcessingSession(spectrometer).state is State.READY
        spectrometer.disconnect_camera()
        qtbot.waitUntil(lambda: session.state is State.NO_AXIS, timeout=WAIT_MS)
    finally:
        spectrometer.shutdown(timeout_s=1.0)

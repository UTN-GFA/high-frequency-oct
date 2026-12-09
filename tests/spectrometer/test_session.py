"""Tests of SpectrometerSession with pytest-qt, SimulatedDriver and VirtualClock.

The I/O thread (list, connect, disconnect and the panel requests, where the
last one wins), the signals that wrap the listener of the controller, the
settings lock, the preemption seen from the interface, ``reserve()`` from the
interface thread and ``shutdown()``.
"""

import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from pytestqt.qtbot import QtBot

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    Fault,
    Frame,
    PreemptedError,
    ReservationError,
    SensorSettings,
    SettingsLockedError,
    SimulatedDriver,
    SimulationModel,
    SpectrometerBusyError,
    SpectrometerReservation,
    SpectrometerSession,
    StreamProfile,
    VirtualClock,
)
from tests.spectrometer.helpers import Worker, wait_until
from tests.spectrometer.qt_helpers import (
    SESSION_SIGNALS,
    WAIT_MS,
    GatedDriver,
    SignalLog,
    connect_session,
)

State = SpectrometerSession.State
FAST = SensorSettings(187, 255, 40, 50)
SLOW = SensorSettings(187, 255, 150, 200)
OTHER = SensorSettings(100, 200, 90, 100)


@pytest.fixture
def session(qtbot: QtBot, driver: SimulatedDriver) -> Iterator[SpectrometerSession]:
    """A disconnected session on the simulator; shut down at the end."""
    session = SpectrometerSession(driver)
    yield session
    session.shutdown(timeout_s=1.0)


@pytest.fixture
def log(session: SpectrometerSession) -> SignalLog:
    """Every signal of the session, as the interface thread receives it."""
    return SignalLog(session, SESSION_SIGNALS)


@pytest.fixture
def connected(qtbot: QtBot, session: SpectrometerSession) -> SpectrometerSession:
    """The session connected to the simulator with ``DEFAULT_SETTINGS``."""
    connect_session(qtbot, session)
    return session


def live_loop(
    session: SpectrometerSession,
    frames: list[Frame],
    stop: threading.Event,
) -> str:
    """Reserve as the live view and read until preempted or stopped."""
    with session.reserve("live_view", preemptible=True) as live:
        try:
            with live.open_stream(StreamProfile.LIVE) as stream:
                while not stop.is_set():
                    frames.append(stream.read_latest())
        except PreemptedError:
            return "preempted"
    return "stopped"


# -- I/O thread: list, connect and disconnect ------------------------------------------


def test_refresh_cameras(
    qtbot: QtBot, session: SpectrometerSession, log: SignalLog
) -> None:
    """The list arrives by camerasChanged, in the interface thread."""
    with qtbot.waitSignal(session.camerasChanged, timeout=WAIT_MS) as blocker:
        session.refresh_cameras()
    assert blocker.args == [["sim"]]
    assert session.cameras == ["sim"]
    qtbot.waitUntil(lambda: log.values("camerasChanged") == [["sim"]])
    assert log.all_in_main_thread()


def test_connect_emits_state_info_and_settings(
    qtbot: QtBot, session: SpectrometerSession, log: SignalLog
) -> None:
    """connect_camera() does not block; the signals arrive in order."""
    assert session.state is State.DISCONNECTED
    assert session.info is None
    session.connect_camera("sim")
    qtbot.waitUntil(lambda: State.CONNECTED in log.values("stateChanged"))
    assert log.names() == [
        "stateChanged",
        "infoChanged",
        "settingsChanged",
        "stateChanged",
    ]
    assert log.values("stateChanged") == [State.CONNECTING, State.CONNECTED]
    info = log.values("infoChanged")[0]
    assert info is session.info
    assert info.camera_id == "sim"
    assert log.values("settingsChanged") == [DEFAULT_SETTINGS]
    assert session.settings == DEFAULT_SETTINGS
    assert log.all_in_main_thread()


def test_connect_twice_is_a_runtime_error(
    qtbot: QtBot, session: SpectrometerSession
) -> None:
    """A second connection, queued or done, is refused at once."""
    session.connect_camera("sim")
    with pytest.raises(RuntimeError):
        session.connect_camera("sim")
    qtbot.waitUntil(lambda: session.state is State.CONNECTED)
    with pytest.raises(RuntimeError):
        session.connect_camera("sim")


def test_failed_connection_reports_the_error(
    qtbot: QtBot, session: SpectrometerSession, log: SignalLog
) -> None:
    """An unknown camera goes back to DISCONNECTED and reports by errorOccurred."""
    with qtbot.waitSignal(session.errorOccurred, timeout=WAIT_MS) as blocker:
        session.connect_camera("img0")
    assert "img0" in blocker.args[0]
    assert "30 s" in blocker.args[0]  # the boot time of the Cobra
    assert session.error_message == blocker.args[0]
    qtbot.waitUntil(lambda: log.values("stateChanged")[-1:] == [State.DISCONNECTED])
    assert session.state is State.DISCONNECTED
    connect_session(qtbot, session)  # and it can connect afterwards


def test_invalid_calibration_warns(
    qtbot: QtBot, driver: SimulatedDriver, tmp_path: Path
) -> None:
    """The fallback to the default calibration arrives by errorOccurred."""
    path = tmp_path / "decreasing.json"
    path.write_text(
        '{"format_version": 1, "coefficients_nm": [880, -0.04], "source": "mala"}',
        encoding="utf-8",
    )
    session = SpectrometerSession(driver, calibration=path)
    try:
        with qtbot.waitSignal(session.errorOccurred, timeout=WAIT_MS) as blocker:
            session.connect_camera("sim")
        assert "Calibración inválida" in blocker.args[0]
        qtbot.waitUntil(lambda: session.state is State.CONNECTED)
        assert "sin documentar" in session.info.calibration_source
    finally:
        session.shutdown(timeout_s=1.0)


def test_disconnect(
    qtbot: QtBot, connected: SpectrometerSession, log: SignalLog
) -> None:
    """disconnect_camera() closes in the I/O thread and keeps the settings."""
    connected.disconnect_camera()
    qtbot.waitUntil(lambda: log.values("stateChanged")[-1:] == [State.DISCONNECTED])
    assert log.values("stateChanged") == [State.DISCONNECTING, State.DISCONNECTED]
    assert log.values("infoChanged") == [None]
    assert log.values("ownerChanged") == ["spectrometer", None]
    assert connected.info is None
    assert connected.settings == DEFAULT_SETTINGS
    connected.disconnect_camera()  # a no-op while disconnected


def test_disconnect_preempts_the_live_view(
    qtbot: QtBot, connected: SpectrometerSession
) -> None:
    """The live view is asked to release and the device closes."""
    stop = threading.Event()
    reader = Worker(lambda: live_loop(connected, [], stop))
    wait_until(lambda: connected.owner == "live_view")
    with qtbot.waitSignal(connected.preemptionRequested, timeout=WAIT_MS) as blocker:
        connected.disconnect_camera()
    assert blocker.args == ["live_view"]
    assert reader.result() == "preempted"
    qtbot.waitUntil(lambda: connected.state is State.DISCONNECTED)


def test_disconnect_with_a_measurement_is_busy(
    qtbot: QtBot, connected: SpectrometerSession
) -> None:
    """With a reservation that locks the settings, disconnecting is refused."""
    acquisition = Worker(
        lambda: connected.reserve("acquisition", lock_settings=True)
    ).result()
    with pytest.raises(SpectrometerBusyError):
        connected.disconnect_camera()
    acquisition.release()
    assert connected.state is State.CONNECTED


# -- request_settings ------------------------------------------------------------------


def test_request_while_disconnected_is_stored_for_the_connection(
    qtbot: QtBot, session: SpectrometerSession, driver: SimulatedDriver, log: SignalLog
) -> None:
    """Disconnected, the request is emitted at once and applied on connecting."""
    session.request_settings(FAST)
    assert session.settings == FAST
    qtbot.waitUntil(lambda: log.values("settingsChanged") == [FAST])
    connect_session(qtbot, session)
    assert session.settings == FAST
    assert (driver.registers["int"], driver.registers["ltm"]) == (40, 50)


def test_request_while_connected_is_applied(
    qtbot: QtBot, connected: SpectrometerSession, driver: SimulatedDriver
) -> None:
    """Connected, the I/O thread applies it and settingsChanged reports it."""
    with qtbot.waitSignal(
        connected.settingsChanged, timeout=WAIT_MS, check_params_cb=lambda s: s == FAST
    ):
        connected.request_settings(FAST)
    assert connected.settings == FAST
    assert driver.commands[-4:] == ["lsc 0", "int 40", "ltm 50", "lsc 1"]


def test_request_rejects_other_types(session: SpectrometerSession) -> None:
    """Only a SensorSettings, which is always valid, can be requested."""
    with pytest.raises(TypeError):
        session.request_settings({"gain": 1})  # type: ignore[arg-type]


def test_last_request_wins_while_another_thread_reads(
    qtbot: QtBot, clock: VirtualClock, model: SimulationModel
) -> None:
    """Requests queued behind a busy I/O thread collapse into the last one.

    Meanwhile the live view reads: every frame has a single configuration, and
    its lines are dated with that configuration's line time.
    """
    driver = GatedDriver(model, clock=clock, seed=1)
    session = SpectrometerSession(driver)
    log = SignalLog(session, ("settingsChanged",))
    try:
        connect_session(qtbot, session)
        frames: list[Frame] = []
        stop = threading.Event()
        reader = Worker(lambda: live_loop(session, frames, stop))
        wait_until(lambda: len(frames) >= 2)
        driver.gate.clear()
        session.refresh_cameras()  # keeps the I/O thread busy
        assert driver.waiting.wait(WAIT_MS / 1000)
        for settings in (FAST, OTHER, SLOW):
            session.request_settings(settings)
        driver.gate.set()
        qtbot.waitUntil(lambda: session.settings == SLOW, timeout=WAIT_MS)
        wait_until(lambda: frames[-1].settings == SLOW)
        stop.set()
        assert reader.result() == "stopped"
    finally:
        session.shutdown(timeout_s=1.0)
    qtbot.waitUntil(lambda: log.values("settingsChanged")[-1:] == [SLOW])
    assert log.values("settingsChanged") == [DEFAULT_SETTINGS, SLOW]
    assert {frame.settings for frame in frames} == {DEFAULT_SETTINGS, SLOW}
    for frame in frames:
        period_s = frame.settings.line_time_us * 1e-6
        np.testing.assert_allclose(np.diff(frame.line_times_s), period_s, rtol=1e-6)


def test_request_waits_for_read_lines(
    qtbot: QtBot, connected: SpectrometerSession
) -> None:
    """A request during read_lines() is applied after it, never inside."""
    reading = threading.Event()
    proceed = threading.Event()

    def progress(lines: int) -> None:
        reading.set()
        proceed.wait(WAIT_MS / 1000)

    def measure() -> Frame:
        with connected.reserve("live_view", preemptible=True) as live:
            return live.read_lines(300, progress=progress)

    reader = Worker(measure)
    assert reading.wait(WAIT_MS / 1000)
    connected.request_settings(FAST)
    qtbot.wait(50)
    assert connected.settings == DEFAULT_SETTINGS  # still reading
    proceed.set()
    frame = reader.result()
    assert frame.settings == DEFAULT_SETTINGS
    assert frame.n_lines == 300
    qtbot.waitUntil(lambda: connected.settings == FAST, timeout=WAIT_MS)


def test_failed_request_reports_and_restores(
    qtbot: QtBot, connected: SpectrometerSession, driver: SimulatedDriver
) -> None:
    """A rejected command: errorOccurred, then settingsChanged with what holds."""
    log = SignalLog(connected, ("settingsChanged", "errorOccurred"))
    driver.inject(Fault.command_err(after=1))  # lsc 0 passes, int 40 fails
    connected.request_settings(FAST)
    qtbot.waitUntil(lambda: log.values("settingsChanged") == [DEFAULT_SETTINGS])
    assert log.names() == ["errorOccurred", "settingsChanged"]
    assert "int 40" in log.values("errorOccurred")[0]
    assert connected.settings == DEFAULT_SETTINGS
    assert connected.state is State.CONNECTED


# -- settings lock ---------------------------------------------------------------------


def test_settings_locked(
    qtbot: QtBot, connected: SpectrometerSession, log: SignalLog
) -> None:
    """A lock_settings reservation locks the panel; only its owner applies."""
    with qtbot.waitSignal(connected.settingsLockedChanged, timeout=WAIT_MS) as blocker:
        acquisition = Worker(
            lambda: connected.reserve("acquisition", lock_settings=True)
        ).result()
    assert blocker.args == [True]
    assert connected.settings_locked
    assert connected.owner == "acquisition"
    with pytest.raises(SettingsLockedError):
        connected.request_settings(FAST)
    with qtbot.waitSignal(
        connected.settingsChanged, timeout=WAIT_MS, check_params_cb=lambda s: s == FAST
    ):
        Worker(lambda: acquisition.apply_settings(FAST)).result()
    with qtbot.waitSignal(connected.settingsLockedChanged, timeout=WAIT_MS) as blocker:
        acquisition.release()
    assert blocker.args == [False]
    assert not connected.settings_locked
    qtbot.waitUntil(lambda: log.values("ownerChanged") == ["acquisition", None])
    assert log.values("settingsLockedChanged") == [True, False]


def test_lock_discards_a_queued_request(
    qtbot: QtBot, clock: VirtualClock, model: SimulationModel
) -> None:
    """A request still queued when the lock arrives is discarded with a warning."""
    driver = GatedDriver(model, clock=clock, seed=1)
    session = SpectrometerSession(driver)
    log = SignalLog(session, ("settingsChanged", "errorOccurred"))
    try:
        connect_session(qtbot, session)
        qtbot.waitUntil(lambda: log.values("settingsChanged") == [DEFAULT_SETTINGS])
        driver.gate.clear()
        session.refresh_cameras()
        assert driver.waiting.wait(WAIT_MS / 1000)
        session.request_settings(FAST)
        acquisition: SpectrometerReservation = Worker(
            lambda: session.reserve("acquisition", lock_settings=True)
        ).result()
        driver.gate.set()
        qtbot.waitUntil(lambda: len(log.values("errorOccurred")) == 1)
        assert "Se descartó" in log.values("errorOccurred")[0]
        assert "acquisition" in log.values("errorOccurred")[0]
        qtbot.waitUntil(lambda: len(log.values("settingsChanged")) == 2)
        assert log.values("settingsChanged") == [DEFAULT_SETTINGS, DEFAULT_SETTINGS]
        qtbot.wait(50)  # the queued request has nothing left to apply
        assert session.settings == DEFAULT_SETTINGS
        acquisition.release()
    finally:
        session.shutdown(timeout_s=1.0)
    assert "int 40" not in driver.commands


# -- preemption and reserve() ----------------------------------------------------------


def test_preemption_is_seen_as_signals(
    qtbot: QtBot, connected: SpectrometerSession, log: SignalLog
) -> None:
    """preemptionRequested(owner), then the owner passes without a None."""
    stop = threading.Event()
    reader = Worker(lambda: live_loop(connected, [], stop))
    qtbot.waitUntil(lambda: log.values("ownerChanged") == ["live_view"])
    acquisition = Worker(lambda: connected.reserve("acquisition", lock_settings=True))
    qtbot.waitUntil(lambda: log.values("preemptionRequested") == ["live_view"])
    assert reader.result() == "preempted"
    reservation = acquisition.result()
    qtbot.waitUntil(lambda: log.values("ownerChanged") == ["live_view", "acquisition"])
    reservation.release()
    qtbot.waitUntil(lambda: log.values("ownerChanged")[-1:] == [None])
    assert log.values("ownerChanged") == ["live_view", "acquisition", None]
    assert log.values("settingsLockedChanged") == [True, False]


def test_reserve_from_the_interface_thread(connected: SpectrometerSession) -> None:
    """reserve() blocks, so the interface thread is refused."""
    with pytest.raises(RuntimeError, match="hilo"):
        connected.reserve("live_view", preemptible=True)
    assert connected.owner is None
    reservation = Worker(lambda: connected.reserve("script")).result()
    assert connected.owner == "script"
    reservation.release()


# -- shutdown --------------------------------------------------------------------------


def test_shutdown_preempts_and_disconnects(
    qtbot: QtBot, connected: SpectrometerSession, log: SignalLog
) -> None:
    """shutdown() preempts the live view, which releases, then closes."""
    stop = threading.Event()
    reader = Worker(lambda: live_loop(connected, [], stop))
    wait_until(lambda: connected.owner == "live_view")
    connected.shutdown(timeout_s=WAIT_MS / 1000)
    assert reader.result() == "preempted"
    assert connected.state is State.DISCONNECTED
    qtbot.waitUntil(lambda: log.values("stateChanged")[-1:] == [State.DISCONNECTED])
    assert "live_view" in log.values("preemptionRequested")
    with pytest.raises(RuntimeError):
        connected.connect_camera("sim")
    with pytest.raises(RuntimeError):
        connected.request_settings(FAST)
    with pytest.raises(RuntimeError):
        connected.refresh_cameras()
    connected.shutdown()  # idempotent


def test_shutdown_invalidates_a_stuck_reservation(
    connected: SpectrometerSession, driver: SimulatedDriver
) -> None:
    """A reservation that does not release is invalidated after timeout_s."""
    reservation = Worker(lambda: connected.reserve("acquisition")).result()
    connected.shutdown(timeout_s=0.05)
    assert connected.state is State.DISCONNECTED
    assert not reservation.active
    assert not driver.acquiring
    with pytest.raises(ReservationError):
        reservation.read_lines(100)


def test_shutdown_while_disconnected(session: SpectrometerSession) -> None:
    """Without a connection, shutdown() only stops the I/O thread."""
    session.shutdown(timeout_s=1.0)
    assert session.state is State.DISCONNECTED
    with pytest.raises(RuntimeError):
        session.connect_camera("sim")


def test_shutdown_during_a_queued_disconnect(
    qtbot: QtBot, connected: SpectrometerSession
) -> None:
    """A disconnect waiting for the live view gives way to shutdown() quietly."""
    log = SignalLog(connected, ("errorOccurred",))
    hold = threading.Event()

    def stubborn_live_view() -> None:
        with connected.reserve("live_view", preemptible=True):
            hold.wait(WAIT_MS / 1000)

    reader = Worker(stubborn_live_view)
    wait_until(lambda: connected.owner == "live_view")
    with qtbot.waitSignal(connected.preemptionRequested, timeout=WAIT_MS):
        connected.disconnect_camera()
    threading.Timer(0.05, hold.set).start()
    connected.shutdown(timeout_s=WAIT_MS / 1000)
    reader.wait()
    assert connected.state is State.DISCONNECTED
    qtbot.wait(20)
    assert log.values("errorOccurred") == []


# -- packaging -------------------------------------------------------------------------


def test_the_packages_do_not_import_qt() -> None:
    """The Model stays Qt-free: the sessions are imported on first access."""
    code = (
        "import sys; import hfoct.spectrometer as s; import hfoct.processing as p; "
        "assert 'PySide6' not in sys.modules; "
        "s.SpectrometerSession, s.SpectrometerPanel, p.ProcessingSession; "
        "assert 'PySide6' in sys.modules"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False, timeout=60)
    assert result.returncode == 0

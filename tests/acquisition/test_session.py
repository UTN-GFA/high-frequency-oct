"""Tests of AcquisitionSession with pytest-qt, SimulatedDriver and VirtualClock.

States and signals of a full sweep, the background questions answered from the
test, cancellation (while starting, at a question and during a take), «stop
after the take», the reservation seen from the spectrometer, the hand-over of
the captured background, presets, the live plan and ``shutdown()``.
"""

import json
import subprocess
import sys
import weakref
from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from hfoct.acquisition import (
    AcquisitionPreferences,
    AcquisitionSession,
    BackgroundOptions,
    ExplicitLineTimes,
    FixedIntegration,
    MeasurementConfigError,
    MeasurementPhase,
    MeasurementSummary,
    PresetError,
    RunStatus,
    SaveOptions,
    TakeStatus,
    load_measurement,
)
from hfoct.acquisition import session as session_module
from hfoct.processing import ProcessingSession
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    NotConnectedError,
    SimulationModel,
    SpectrometerSession,
    VirtualClock,
)
from tests.acquisition.conftest import quick_config
from tests.acquisition.qt_helpers import ACQUISITION_SIGNALS, GatedDriver, LiveHolder
from tests.spectrometer.qt_helpers import WAIT_MS, SignalLog, connect_session

State = AcquisitionSession.State

# One point with DEFAULT_SETTINGS: its captured background matches the
# settings restored at the end, so it goes to the processing session.
DEFAULT_POINT = {
    "sweep": ExplicitLineTimes((float(DEFAULT_SETTINGS.line_time_us),)),
    "integration": FixedIntegration(DEFAULT_SETTINGS.integration_time_us),
}


@pytest.fixture
def driver(clock: VirtualClock, model: SimulationModel) -> GatedDriver:
    """A simulated device on the virtual clock that can hold a read."""
    return GatedDriver(model, clock=clock, seed=1)


@pytest.fixture
def spectrometer(qtbot: QtBot, driver: GatedDriver) -> Iterator[SpectrometerSession]:
    """A spectrometer session connected to the simulator."""
    spectrometer = SpectrometerSession(driver)
    connect_session(qtbot, spectrometer)
    yield spectrometer
    spectrometer.shutdown(timeout_s=1.0)


@pytest.fixture
def processing(spectrometer: SpectrometerSession) -> ProcessingSession:
    """The processing session that follows the spectrometer."""
    return ProcessingSession(spectrometer)


@pytest.fixture
def session(
    qtbot: QtBot,
    spectrometer: SpectrometerSession,
    processing: ProcessingSession,
    tmp_path: Path,
) -> Iterator[AcquisitionSession]:
    """An acquisition session with a temporary data folder and presets folder."""
    preferences = AcquisitionPreferences(
        data_root=str(tmp_path / "datos"), operator="Ana"
    )
    session = AcquisitionSession(
        spectrometer, processing, preferences, presets_dir=tmp_path / "presets"
    )
    yield session
    session.shutdown(timeout_s=5.0)


@pytest.fixture
def log(session: AcquisitionSession) -> SignalLog:
    """Every signal of the session, as the interface thread receives it."""
    return SignalLog(session, ACQUISITION_SIGNALS)


def answer_prompts(session: AcquisitionSession, *, ok: bool = True) -> None:
    """Answer every question as soon as it arrives.

    The slot keeps a weak reference: a lambda that captured the session would
    make a cycle, and the cyclic collector may free a ``QObject`` in another
    thread.
    """
    ref = weakref.ref(session)

    def answer(_message: str) -> None:
        if (target := ref()) is not None:
            target.answer_prompt(ok)

    session.promptRequested.connect(answer)


def wait_finished(qtbot: QtBot, session: AcquisitionSession) -> MeasurementSummary:
    """Wait for ``finished`` and return its summary."""
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        pass
    return blocker.args[0]


def start_and_wait(
    qtbot: QtBot, session: AcquisitionSession, **kwargs: bool
) -> MeasurementSummary:
    """Start and wait for ``finished``."""
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        session.start(**kwargs)
    return blocker.args[0]


# -- a full sweep ----------------------------------------------------------------------


def test_full_sweep(
    qtbot: QtBot,
    session: AcquisitionSession,
    processing: ProcessingSession,
    log: SignalLog,
) -> None:
    """Background, two takes, progress, finished and a readable measurement."""
    session.set_config(
        quick_config(save=SaveOptions(), background=BackgroundOptions(capture=True))
    )
    answer_prompts(session)
    summary = start_and_wait(qtbot, session)

    assert summary.status is RunStatus.COMPLETED
    assert session.state is State.FINISHED
    assert session.summary is summary
    states = log.values("stateChanged")
    assert states[0] is State.STARTING
    assert states[-1] is State.FINISHED
    assert State.WAITING_USER in states
    assert State.RUNNING in states
    prompts = log.values("promptRequested")
    assert [p.split()[0] for p in prompts] == ["Tapa", "Destapa"]
    progress = log.values("progressChanged")
    assert {p.phase for p in progress} >= {
        MeasurementPhase.BACKGROUND,
        MeasurementPhase.RUNNING,
    }
    assert progress[-1].take_index == 1
    assert progress[-1].lines_read == progress[-1].n_lines
    takes = log.values("takeFinished")
    assert [(t.index, t.status) for t in takes] == [
        (0, TakeStatus.OK),
        (1, TakeStatus.OK),
    ]
    assert log.names()[-1] == "finished"
    assert log.all_in_main_thread()
    # The plan of the run is the one with the reserved device.
    assert not session.plan.provisional

    measurement = load_measurement(summary.folder)
    assert measurement.status == "completed"
    assert measurement.n_takes == 2
    assert measurement.meta["name"] == "prueba"
    assert measurement.take(1).peak_opd_nm is not None
    # No captured background matches the restored settings: nothing handed.
    assert summary.session_background is None
    assert processing.background is None


def test_captured_background_is_handed_over(
    qtbot: QtBot, session: AcquisitionSession, processing: ProcessingSession
) -> None:
    """The background captured with the restored settings goes to processing."""
    session.set_config(
        quick_config(**DEFAULT_POINT, background=BackgroundOptions(capture=True))
    )
    answer_prompts(session)
    with qtbot.waitSignal(processing.backgroundChanged, timeout=WAIT_MS):
        summary = start_and_wait(qtbot, session)
    assert summary.session_background is not None
    assert processing.background is summary.session_background
    assert processing.background.settings == DEFAULT_SETTINGS


def test_the_reservation_pauses_the_live_view(
    qtbot: QtBot, session: AcquisitionSession, spectrometer: SpectrometerSession
) -> None:
    """The measurement preempts the live view and locks the panel while it runs."""
    holder = LiveHolder(spectrometer)
    assert spectrometer.owner == "live_view"
    session.set_config(quick_config(background=BackgroundOptions(capture=True)))
    session.start()
    assert holder.preempted.wait(WAIT_MS / 1000)
    holder.release.set()
    qtbot.waitUntil(lambda: session.state is State.WAITING_USER, timeout=WAIT_MS)
    assert spectrometer.owner == "acquisition"
    assert spectrometer.settings_locked
    answer_prompts(session)
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS):
        session.answer_prompt(True)  # noqa: FBT003
    holder.join()
    qtbot.waitUntil(lambda: spectrometer.owner is None, timeout=WAIT_MS)
    assert not spectrometer.settings_locked


# -- questions and cancellation --------------------------------------------------------


def test_answer_no_cancels_without_takes(
    qtbot: QtBot, session: AcquisitionSession, log: SignalLog
) -> None:
    """«Cancelar medición» at the first question: CANCELLED, no takes."""
    session.set_config(quick_config(background=BackgroundOptions(capture=True)))
    answer_prompts(session, ok=False)
    summary = start_and_wait(qtbot, session)
    assert summary.status is RunStatus.CANCELLED
    assert summary.takes == ()
    assert session.state is State.FINISHED
    assert State.STOPPING in log.values("stateChanged")


def test_cancel_at_a_question(qtbot: QtBot, session: AcquisitionSession) -> None:
    """cancel() releases a pending question."""
    session.set_config(quick_config(background=BackgroundOptions(capture=True)))
    with qtbot.waitSignal(session.promptRequested, timeout=WAIT_MS):
        session.start()
    assert session.state is State.WAITING_USER
    assert session.prompt_message is not None
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        session.cancel()
        assert session.state is State.STOPPING
        assert session.prompt_message is None
        session.cancel()  # idempotent
    assert blocker.args[0].status is RunStatus.CANCELLED
    assert session.state is State.FINISHED


def test_answer_prompt_outside_a_question(session: AcquisitionSession) -> None:
    """answer_prompt() without a pending question is a RuntimeError."""
    with pytest.raises(RuntimeError):
        session.answer_prompt(True)  # noqa: FBT003


def test_failing_question_ends_failed(
    qtbot: QtBot, session: AcquisitionSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If ask() raises, the measurement ends FAILED with the error."""

    def broken(self: object, message: str) -> bool:
        raise RuntimeError(message)

    monkeypatch.setattr(session_module._SessionListener, "ask", broken)  # noqa: SLF001
    session.set_config(quick_config(background=BackgroundOptions(capture=True)))
    with qtbot.waitSignal(session.errorOccurred, timeout=WAIT_MS):
        summary = start_and_wait(qtbot, session)
    assert summary.status is RunStatus.FAILED
    assert summary.folder is not None
    assert session.state is State.FINISHED
    assert "failed" in session.error_message


def test_cancel_while_starting(
    qtbot: QtBot,
    session: AcquisitionSession,
    spectrometer: SpectrometerSession,
    tmp_path: Path,
) -> None:
    """cancel() in STARTING waits for the reservation and goes back to IDLE."""
    holder = LiveHolder(spectrometer)
    session.set_config(quick_config())
    session.start()
    assert holder.preempted.wait(WAIT_MS / 1000)
    assert session.state is State.STARTING
    session.cancel()
    assert session.state is State.STARTING
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        holder.join()
    summary = blocker.args[0]
    assert summary.folder is None
    assert summary.status is RunStatus.CANCELLED
    assert session.state is State.IDLE
    data = tmp_path / "datos"
    assert not data.exists() or not any(data.iterdir())
    qtbot.waitUntil(lambda: spectrometer.owner is None, timeout=WAIT_MS)


def test_cancel_during_a_take(
    qtbot: QtBot, session: AcquisitionSession, driver: GatedDriver
) -> None:
    """A cancel during take 1 discards it; take 0 stays."""
    session.set_config(quick_config())
    driver.hold_at(2)
    session.start()
    assert driver.waiting.wait(WAIT_MS / 1000)
    qtbot.waitUntil(lambda: session.state is State.RUNNING, timeout=WAIT_MS)
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        session.cancel()
        assert session.state is State.STOPPING
        driver.gate.set()
    summary = blocker.args[0]
    assert summary.status is RunStatus.CANCELLED
    assert [t.index for t in summary.takes] == [0]
    assert load_measurement(summary.folder).n_takes == 1


def test_stop_after_the_take(
    qtbot: QtBot, session: AcquisitionSession, driver: GatedDriver
) -> None:
    """request_stop() during take 0 saves it and stops: STOPPED."""
    session.set_config(quick_config())
    driver.hold_at(1)
    session.start()
    assert driver.waiting.wait(WAIT_MS / 1000)
    qtbot.waitUntil(lambda: session.state is State.RUNNING, timeout=WAIT_MS)
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        session.request_stop()
        assert session.state is State.STOPPING
        driver.gate.set()
    summary = blocker.args[0]
    assert summary.status is RunStatus.STOPPED
    assert [t.status for t in summary.takes] == [TakeStatus.OK]


def test_request_stop_outside_running_does_nothing(
    session: AcquisitionSession,
) -> None:
    """request_stop() and cancel() in IDLE are no-ops."""
    session.request_stop()
    session.cancel()
    assert session.state is State.IDLE


def test_shutdown_with_a_measurement_in_progress(
    qtbot: QtBot,
    session: AcquisitionSession,
    driver: GatedDriver,
    spectrometer: SpectrometerSession,
) -> None:
    """shutdown() cancels, waits for the thread and refuses new work."""
    session.set_config(quick_config())
    driver.hold_at(1)
    session.start()
    assert driver.waiting.wait(WAIT_MS / 1000)
    driver.gate.set()
    session.shutdown(timeout_s=5.0)
    assert not session._thread.isRunning()  # noqa: SLF001
    assert spectrometer.owner is None
    with pytest.raises(RuntimeError):
        session.start()
    session.shutdown()  # idempotent


# -- start() errors --------------------------------------------------------------------


def test_start_with_plan_errors(session: AcquisitionSession) -> None:
    """A plan with errors does not start (V1: 10 µs is out of range)."""
    session.set_config(quick_config(sweep=ExplicitLineTimes((10.0,))))
    assert not session.plan.ok
    with pytest.raises(MeasurementConfigError) as raised:
        session.start()
    assert raised.value.issues[0].code == "V1"
    assert session.state is State.IDLE


def test_start_without_raw_needs_confirmation(
    qtbot: QtBot, session: AcquisitionSession
) -> None:
    """Without raw signal, start() needs confirm_no_raw (V11)."""
    session.set_config(
        quick_config(save=SaveOptions(raw=False, peaks=True)),
    )
    with pytest.raises(MeasurementConfigError):
        session.start()
    summary = start_and_wait(qtbot, session, confirm_no_raw=True)
    assert summary.status is RunStatus.COMPLETED
    assert load_measurement(summary.folder).take(0).raw is None


def test_start_disconnected(
    qtbot: QtBot, session: AcquisitionSession, spectrometer: SpectrometerSession
) -> None:
    """Without spectrometer the plan is provisional and start() refuses."""
    with qtbot.waitSignal(session.planChanged, timeout=WAIT_MS):
        spectrometer.disconnect_camera()
    qtbot.waitUntil(lambda: not session.connected, timeout=WAIT_MS)
    assert session.plan.provisional
    assert session.plan.issue("V19") is not None
    with pytest.raises(NotConnectedError):
        session.start()


def test_setup_error_goes_back_to_idle(
    qtbot: QtBot, session: AcquisitionSession, spectrometer: SpectrometerSession
) -> None:
    """A reservation that cannot be granted: IDLE, errorOccurred and finished."""
    reservation = spectrometer.controller.reserve("other", preemptible=False)
    try:
        session.set_config(quick_config())
        with qtbot.waitSignal(session.errorOccurred, timeout=WAIT_MS):
            summary = start_and_wait(qtbot, session)
    finally:
        reservation.release()
    assert summary.folder is None
    assert summary.status is RunStatus.FAILED
    assert "reservar" in summary.error
    assert session.state is State.IDLE


# -- configuration, plan and presets ---------------------------------------------------


def test_initial_config_from_preferences(session: AcquisitionSession) -> None:
    """Without a last configuration, the default one with the operator."""
    assert session.state is State.IDLE
    assert session.config.operator == "Ana"
    assert session.plan.ok
    assert session.preferences.operator == "Ana"
    assert session.preferences.last_config == session.config


def test_set_config_replans(
    qtbot: QtBot, session: AcquisitionSession, log: SignalLog
) -> None:
    """set_config() emits configChanged and planChanged with the new plan."""
    config = quick_config(sweep=ExplicitLineTimes((100.0, 200.0, 300.0)))
    session.set_config(config)
    assert session.config is config
    assert len(session.plan.takes) == 3
    qtbot.waitUntil(lambda: bool(log.values("planChanged")), timeout=WAIT_MS)
    assert log.values("configChanged") == [config]
    assert log.values("planChanged")[-1] is session.plan
    assert session.plan.config is config


def test_set_config_outside_editing_states(
    qtbot: QtBot, session: AcquisitionSession
) -> None:
    """While a measurement runs the configuration cannot change."""
    session.set_config(quick_config(background=BackgroundOptions(capture=True)))
    with qtbot.waitSignal(session.promptRequested, timeout=WAIT_MS):
        session.start()
    with pytest.raises(RuntimeError):
        session.set_config(quick_config())
    with pytest.raises(RuntimeError):
        session.load_preset("x")
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS):
        session.cancel()
    # FINISHED: editing goes back to IDLE.
    session.set_config(quick_config(name="otra"))
    assert session.state is State.IDLE


def test_new_measurement_and_repeat(qtbot: QtBot, session: AcquisitionSession) -> None:
    """From FINISHED, start() again uses a new folder; new_measurement() → IDLE."""
    session.set_config(quick_config())
    first = start_and_wait(qtbot, session)
    second = start_and_wait(qtbot, session)
    assert first.folder != second.folder
    session.new_measurement()
    assert session.state is State.IDLE


def test_presets_round_trip(session: AcquisitionSession, tmp_path: Path) -> None:
    """Save, list, load, export, import and delete presets."""
    config = quick_config(name="barrido", repetitions=3)
    session.set_config(config)
    session.save_preset("barrido")
    assert session.presets == ["barrido"]
    session.set_config(quick_config())
    session.load_preset("barrido")
    assert session.config == config
    exported = session.export_preset(tmp_path / "fuera" / "copia")
    assert exported.suffix == ".json"
    session.delete_preset("barrido")
    assert session.presets == []
    session.set_config(quick_config())
    session.import_preset(exported)
    assert session.config == config
    assert session.presets == ["copia"]
    with pytest.raises(PresetError):
        session.load_preset("no-existe")
    with pytest.raises(PresetError):
        session.delete_preset("no-existe")
    with pytest.raises(PresetError):
        session.save_preset("  ")


def test_invalid_preset_changes_nothing(
    session: AcquisitionSession, tmp_path: Path
) -> None:
    """A preset of another version raises PresetError and keeps the draft."""
    folder = session.presets_dir
    folder.mkdir(parents=True)
    (folder / "viejo.json").write_text(
        json.dumps({"format": "hfoct.acquisition.preset", "format_version": 9}),
        encoding="utf-8",
    )
    before = session.config
    with pytest.raises(PresetError):
        session.load_preset("viejo")
    assert session.config is before


def test_set_data_root(
    qtbot: QtBot, session: AcquisitionSession, tmp_path: Path
) -> None:
    """set_data_root() creates the folder and emits dataRootChanged."""
    target = tmp_path / "otra" / "carpeta"
    with qtbot.waitSignal(session.dataRootChanged, timeout=WAIT_MS):
        session.set_data_root(target)
    assert target.is_dir()
    assert session.data_root == str(target)
    assert session.preferences.data_root == str(target)


def test_replans_on_settings_change(
    qtbot: QtBot, session: AcquisitionSession, spectrometer: SpectrometerSession
) -> None:
    """A change of the panel settings replans (gain comes from the panel)."""
    new = DEFAULT_SETTINGS.__class__(100, 200, 90, 100)
    with qtbot.waitSignal(
        session.planChanged,
        timeout=WAIT_MS,
        check_params_cb=lambda plan: plan.points[0].settings.gain == 100,
    ):
        spectrometer.request_settings(new)


def test_import_without_qt() -> None:
    """Importing hfoct.acquisition does not import PySide6; Qt classes load lazily."""
    code = (
        "import sys, hfoct.acquisition as acq; "
        "assert 'PySide6' not in sys.modules, 'PySide6 importado'; "
        "from PySide6.QtWidgets import QApplication; "
        "assert hasattr(acq, 'AcquisitionSession'); "
        "assert hasattr(acq, 'MeasurementView')"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False, timeout=60)
    assert result.returncode == 0

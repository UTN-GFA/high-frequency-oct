"""Tests of MeasurementView and its screens (ConfigView, ProgressView, SummaryView)."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFileDialog
from pytestqt.qtbot import QtBot

from hfoct.acquisition import (
    AcquisitionPreferences,
    AcquisitionSession,
    BackgroundOptions,
    ExplicitLineTimes,
    FixedDuration,
    FixedIntegration,
    FixedLines,
    FixedPeriods,
    FractionOfLineTime,
    FrequencyGrid,
    LineTimeMinus,
    MeasurementConfigError,
    MeasurementPhase,
    MeasurementProgress,
    MeasurementView,
    RunStatus,
    SaveOptions,
    load_measurement,
)
from hfoct.acquisition import views as views_module
from hfoct.acquisition.views import (
    ERROR_STYLE,
    clock_text,
    duration_text,
    notebook_text,
    number_text,
    numbers_text,
    parse_numbers,
    size_text,
)
from hfoct.processing import ProcessingSession
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    SimulationModel,
    SpectrometerSession,
    VirtualClock,
)
from tests.acquisition.conftest import quick_config
from tests.acquisition.qt_helpers import GatedDriver
from tests.spectrometer.qt_helpers import WAIT_MS, connect_session

State = AcquisitionSession.State


@pytest.fixture
def driver(clock: VirtualClock, model: SimulationModel) -> GatedDriver:
    """A simulated device on the virtual clock that can hold a read."""
    return GatedDriver(model, clock=clock, seed=1)


@pytest.fixture
def spectrometer(qtbot: QtBot, driver: GatedDriver) -> Iterator[SpectrometerSession]:
    """A spectrometer session connected to the simulator."""
    session = SpectrometerSession(driver)
    connect_session(qtbot, session)
    yield session
    session.shutdown(timeout_s=1.0)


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
    """An acquisition session with temporary data and presets folders."""
    preferences = AcquisitionPreferences(
        data_root=str(tmp_path / "datos"), operator="Ana"
    )
    acq = AcquisitionSession(
        spectrometer, processing, preferences, presets_dir=tmp_path / "presets"
    )
    yield acq
    acq.shutdown(timeout_s=5.0)


@pytest.fixture
def view(qtbot: QtBot, session: AcquisitionSession) -> MeasurementView:
    """The Medición tab shown offscreen."""
    widget = MeasurementView(session)
    qtbot.addWidget(widget)
    widget.resize(1100, 800)
    widget.show()
    return widget


# -- formatting and parsing helpers ------------------------------------------------


def test_formatting_helpers() -> None:
    """Numbers, durations, clocks, sizes and notebook lines format as expected."""
    assert number_text(83.333) == "83,33"
    assert number_text(400.0) == "400"
    assert duration_text(0.25) == "0,25 s"
    assert duration_text(54.0) == "54 s"
    assert duration_text(90.0) == "1:30"
    assert duration_text(3665.0) == "1:01:05"
    assert duration_text(float("nan")) == "—"
    assert clock_text(75.0) == "1:15"
    assert clock_text(3661.0) == "1:01:01"
    assert clock_text(float("inf")) == "—"
    assert size_text(500) == "500 B"
    assert size_text(45_300_000) == "45,3 MB"
    assert notebook_text(r"D:\datos\m1") == 'load_measurement(r"D:\\datos\\m1")'


def test_parse_and_numbers_round_trip() -> None:
    """parse_numbers accepts semicolons, spaces and decimal commas."""
    parsed = parse_numbers("1, 5; 10 83,33", "sweep")
    assert parsed == pytest.approx((1.0, 5.0, 10.0, 83.33))
    assert numbers_text((1.0, 5.0, 83.33)) == "1; 5; 83,33"

    with pytest.raises(MeasurementConfigError) as err_bad:
        parse_numbers("10; abc", "sweep")
    assert err_bad.value.issues[0].field == "sweep"

    with pytest.raises(MeasurementConfigError) as err_empty:
        parse_numbers("  ; ", "sweep")
    assert err_empty.value.issues[0].field == "sweep"


# -- ConfigView --------------------------------------------------------------------


def test_config_view_edits_sweep_rules_and_save_options(
    view: MeasurementView, session: AcquisitionSession
) -> None:
    """Editing controls updates session.config and session.plan."""
    cfg = view.config_view
    assert cfg.operator_edit.text() == "Ana"

    # Switch to FrequencyGrid and FixedPeriods.
    cfg.grid_radio.setChecked(True)
    cfg.frequencies_edit.setText("100; 200")
    cfg.frequencies_edit.textEdited.emit("100; 200")
    cfg.lpp_edit.setText("16")
    cfg.lpp_edit.textEdited.emit("16")
    assert isinstance(session.config.sweep, FrequencyGrid)
    assert session.config.sweep.frequencies_hz == (100.0, 200.0)

    # Integration rules: line_time_minus -> fraction -> fixed.
    cfg.integration_kind_box.setCurrentIndex(
        cfg.integration_kind_box.findData("line_time_minus")
    )
    cfg.integration_value.setValue(4)
    assert isinstance(session.config.integration, LineTimeMinus)
    assert session.config.integration.margin_us == 4

    cfg.integration_kind_box.setCurrentIndex(
        cfg.integration_kind_box.findData("fraction")
    )
    cfg.integration_value.setValue(0.5)
    assert isinstance(session.config.integration, FractionOfLineTime)
    assert session.config.integration.fraction == pytest.approx(0.5)

    cfg.integration_kind_box.setCurrentIndex(cfg.integration_kind_box.findData("fixed"))
    cfg.integration_value.setValue(10)
    assert session.config.integration == FixedIntegration(10)

    # Length rules: duration -> periods -> lines.
    cfg.length_kind_box.setCurrentIndex(cfg.length_kind_box.findData("duration"))
    cfg.length_value.setValue(0.5)
    assert session.config.length == FixedDuration(0.5)

    cfg.length_kind_box.setCurrentIndex(cfg.length_kind_box.findData("periods"))
    cfg.length_value.setValue(4.0)
    assert session.config.length == FixedPeriods(4.0)

    cfg.length_kind_box.setCurrentIndex(cfg.length_kind_box.findData("lines"))
    cfg.length_value.setValue(200)
    assert session.config.length == FixedLines(200)

    # Switch back to ExplicitLineTimes, adjust repetitions, order, save & errors.
    cfg.list_radio.setChecked(True)
    cfg.line_times_edit.setText("100; 200")
    cfg.line_times_edit.textEdited.emit("100; 200")
    assert session.config.sweep == ExplicitLineTimes((100.0, 200.0))

    cfg.repetitions_box.setValue(2)
    cfg.order_box.setCurrentIndex(cfg.order_box.findData("interleaved"))
    cfg.spectra_check.setChecked(True)
    cfg.background_check.setChecked(False)
    cfg.retries_box.setValue(1)
    cfg.lost_lines_check.setChecked(True)

    assert session.config.repetitions == 2
    assert session.config.order == "interleaved"
    assert session.config.save.spectra
    assert not session.config.background.capture
    assert session.config.errors.retries == 1
    assert session.config.errors.accept_lost_lines
    assert cfg.plan_table.rowCount() == len(session.plan.takes) == 4


def test_config_view_invalid_input_and_plan_issue_selection(
    qtbot: QtBot,
    view: MeasurementView,
    session: AcquisitionSession,
    spectrometer: SpectrometerSession,
) -> None:
    """Invalid input marks the field and disables start; issue click selects rows."""
    cfg = view.config_view

    # Invalid token in line_times_edit marks it and disables start_button.
    cfg.line_times_edit.setText("100; nope")
    cfg.line_times_edit.textEdited.emit("100; nope")
    assert not cfg.draft_ok
    assert cfg.line_times_edit.styleSheet() == ERROR_STYLE
    assert not cfg.start_button.isEnabled()

    # Valid out-of-range sweep -> V1 plan error, issue click selects affected takes.
    cfg.line_times_edit.setText("10; 100")
    cfg.line_times_edit.textEdited.emit("10; 100")
    assert cfg.draft_ok
    assert not session.plan.ok
    assert not cfg.start_button.isEnabled()
    assert cfg.issues_list.count() >= 1
    cfg._on_issue_clicked(cfg.issues_list.item(0))  # noqa: SLF001
    selected_rows = {idx.row() for idx in cfg.plan_table.selectedIndexes()}
    assert 0 in selected_rows

    # Valid config + disconnected spectrometer -> start_button disabled.
    cfg.line_times_edit.setText("100")
    cfg.line_times_edit.textEdited.emit("100")
    assert cfg.start_button.isEnabled()
    spectrometer.disconnect_camera()
    qtbot.waitUntil(lambda: not session.connected, timeout=WAIT_MS)
    assert not cfg.start_button.isEnabled()


def test_config_view_v11_no_raw_confirmation(
    qtbot: QtBot,
    view: MeasurementView,
    session: AcquisitionSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unchecking raw or starting without raw asks via ask_user (V11)."""
    cfg = view.config_view
    answers = iter([False, True, False, True])
    prompts: list[str] = []

    def fake_ask(_parent: object, _title: str, text: str) -> bool:
        prompts.append(text)
        return next(answers)

    monkeypatch.setattr(views_module, "ask_user", fake_ask)

    # Uncheck raw -> False keeps raw checked.
    cfg.raw_check.setChecked(False)
    assert cfg.raw_check.isChecked()
    assert session.config.save.raw

    # Uncheck raw -> True unchecks and sets no_raw_confirmed.
    cfg.raw_check.setChecked(False)
    assert not cfg.raw_check.isChecked()
    assert cfg.no_raw_confirmed
    assert not session.config.save.raw

    # Simulate loaded config without raw (no_raw_confirmed=False): start asks again.
    session.set_config(quick_config(save=SaveOptions(raw=False, peaks=True)))
    assert not cfg.no_raw_confirmed

    cfg.start_button.click()  # answers False -> stays IDLE
    assert session.state is State.IDLE

    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        cfg.start_button.click()  # answers True -> runs and finishes
    assert blocker.args[0].status is RunStatus.COMPLETED
    assert len(prompts) == 4


def test_config_view_presets_and_data_root(
    view: MeasurementView,
    session: AcquisitionSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Save, load, delete, import/export presets and change data_root."""
    cfg = view.config_view
    session.set_config(quick_config(name="mi-barrido"))

    # Save and load preset.
    cfg.preset_box.setCurrentText("rapido")
    cfg.save_current_preset()
    assert "rapido" in session.presets

    session.set_config(quick_config(name="otro"))
    cfg.preset_box.setCurrentText("rapido")
    cfg.load_selected_preset()
    assert session.config.name == "mi-barrido"

    # Export and import via monkeypatched QFileDialog.
    exported = tmp_path / "exportado.json"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(exported), "")
    )
    cfg.export_button.click()
    assert exported.is_file()

    session.set_config(quick_config(name="cambiado"))
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(exported), "")
    )
    cfg.import_button.click()
    assert session.config.name == "mi-barrido"

    # Delete preset (confirmed via ask_user).
    monkeypatch.setattr(views_module, "ask_user", lambda *_a: True)
    cfg.preset_box.setCurrentText("rapido")
    cfg.delete_selected_preset()
    assert "rapido" not in session.presets

    # Update data_root via browse dialog.
    new_root = tmp_path / "datos_nuevos"
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", lambda *_a, **_kw: str(new_root)
    )
    cfg.data_root_button.click()
    assert session.data_root == str(new_root)
    assert cfg.data_root_edit.text() == str(new_root)


# -- BackgroundPrompt, ProgressView, SummaryView & end-to-end ----------------------


def test_ui_end_to_end_with_background_and_summary(
    qtbot: QtBot, view: MeasurementView, session: AcquisitionSession
) -> None:
    """Config -> BackgroundPrompt (cover/uncover) -> Progress -> Summary -> load."""
    cfg = view.config_view
    prog = view.progress_view
    summ = view.summary_view

    session.set_config(
        quick_config(
            name="ui-completo",
            sweep=ExplicitLineTimes((float(DEFAULT_SETTINGS.line_time_us),)),
            integration=FixedIntegration(DEFAULT_SETTINGS.integration_time_us),
            save=SaveOptions(),
            background=BackgroundOptions(capture=True, lines=100),
        )
    )
    assert view.stack.currentWidget() is cfg

    # Start -> switches to ProgressView and shows cover prompt.
    cfg.start_button.click()
    qtbot.waitUntil(lambda: session.state is State.WAITING_USER, timeout=WAIT_MS)
    assert view.stack.currentWidget() is prog
    assert prog.prompt.isVisible()
    assert "Tapa" in prog.prompt.message_label.text()

    # Click Continuar -> captures background -> shows uncover prompt.
    prog.prompt.continue_button.click()
    qtbot.waitUntil(
        lambda: (
            session.state is State.WAITING_USER
            and prog.prompt.isVisible()
            and "Destapa" in prog.prompt.message_label.text()
        ),
        timeout=WAIT_MS,
    )

    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        prog.prompt.continue_button.click()
    summary = blocker.args[0]
    assert summary.status is RunStatus.COMPLETED
    assert view.stack.currentWidget() is summ
    assert "completa" in summ.header_label.text()
    assert "1 ok" in summ.counts_label.text()
    assert "✓" in prog.takes_label.text()
    assert "picos en el borde" in prog.last_take_label.text()

    # Copy folder & notebook line to clipboard.
    summ.copy_folder()
    assert QGuiApplication.clipboard().text() == str(summary.folder)
    summ.copy_notebook_line()
    assert QGuiApplication.clipboard().text() == notebook_text(summary.folder)

    # Read back the saved measurement.
    loaded = load_measurement(summary.folder)
    assert loaded.n_takes == 1
    assert loaded.take(0).raw.shape == (200, 2048)

    # Repeat starts a new measurement in another folder, then New returns to ConfigView.
    session.set_config(quick_config(background=BackgroundOptions(capture=False)))
    cfg.start_button.click()
    qtbot.waitUntil(lambda: session.state is State.FINISHED, timeout=WAIT_MS)
    first_folder = session.summary.folder

    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as repeat_blocker:
        summ.repeat_button.click()
    assert repeat_blocker.args[0].folder != first_folder

    summ.new_button.click()
    assert session.state is State.IDLE
    assert view.stack.currentWidget() is cfg


def test_background_prompt_cancel_and_progress_stop_or_cancel(
    qtbot: QtBot,
    view: MeasurementView,
    session: AcquisitionSession,
    driver: GatedDriver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel at prompt, stop after take, and cancel confirmation on long takes."""
    prog = view.progress_view

    # 1) Cancel from BackgroundPrompt.
    session.set_config(quick_config(background=BackgroundOptions(capture=True)))
    view.config_view.start_button.click()
    qtbot.waitUntil(lambda: session.state is State.WAITING_USER, timeout=WAIT_MS)
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as blocker:
        prog.prompt.cancel_button.click()
    assert blocker.args[0].status is RunStatus.CANCELLED
    session.new_measurement()

    # 2) Stop after take 0 while gated in take 0.
    session.set_config(quick_config(sweep=ExplicitLineTimes((100.0, 200.0))))
    driver.hold_at(1)
    view.config_view.start_button.click()
    qtbot.waitUntil(
        lambda: driver.waiting.is_set() and session.state is State.RUNNING,
        timeout=WAIT_MS,
    )
    prog.stop_button.click()
    assert session.state is State.STOPPING
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as stop_blocker:
        driver.gate.set()
    assert stop_blocker.args[0].status is RunStatus.STOPPED
    assert len(stop_blocker.args[0].takes) == 1
    session.new_measurement()

    # 3) Cancel confirmation when take estimated duration > LONG_TAKE_S (10 s).
    session.set_config(
        quick_config(
            sweep=ExplicitLineTimes((60_000.0,)),
            length=FixedLines(300),  # 300 * 60 ms = 18 s > 10 s
        )
    )
    driver.hold_at(1)
    view.config_view.start_button.click()
    qtbot.waitUntil(
        lambda: (
            driver.waiting.is_set()
            and session.state is State.RUNNING
            and session.progress is not None
        ),
        timeout=WAIT_MS,
    )

    asked: list[str] = []
    answers = iter([False, True])
    monkeypatch.setattr(
        views_module,
        "ask_user",
        lambda _p, _t, text: asked.append(text) or next(answers),
    )

    prog.cancel_button.click()  # False -> keeps running
    assert len(asked) == 1
    assert session.state is State.RUNNING

    prog.cancel_button.click()  # True -> cancels
    assert len(asked) == 2
    assert session.state is State.STOPPING
    with qtbot.waitSignal(session.finished, timeout=WAIT_MS) as cancel_blocker:
        driver.gate.set()
    assert cancel_blocker.args[0].status is RunStatus.CANCELLED


def test_progress_view_updates_warnings_and_symbols(
    view: MeasurementView, session: AcquisitionSession
) -> None:
    """ProgressView renders progress bars, warnings and take symbols."""
    prog = view.progress_view
    prog.reset()
    progress = MeasurementProgress(
        phase=MeasurementPhase.RUNNING,
        take_index=0,
        n_takes=2,
        settings=DEFAULT_SETTINGS,
        lines_read=50,
        n_lines=100,
        attempt=2,
        elapsed_s=1.5,
        remaining_s=4.5,
        bytes_written=2048,
        folder=Path("D:/datos/m1"),
    )
    prog.show_progress(progress)
    assert prog.take_bar.value() == 50
    assert "50 / 100" in prog.take_bar.format()
    assert "0:02 transcurrido" in prog.time_label.text()
    assert "2 kB" in prog.written_label.text()
    assert "0⟳(2/3)" in prog.takes_label.text()

    session.warningIssued.emit("Aviso de prueba")
    assert prog.warnings_list.count() == 1
    assert prog.warnings_label.text() == "Avisos (1)"

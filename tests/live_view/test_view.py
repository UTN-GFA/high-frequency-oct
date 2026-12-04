"""Smoke tests of the View: the tab builds, draws offscreen and drives the session."""

from collections.abc import Iterator
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from pytestqt.qtbot import QtBot

from hfoct.live_view import LiveView, LiveViewSession, Notice, NoticeAction, NoticeKind
from hfoct.live_view.monitor import LiveStats, Severity
from hfoct.live_view.plot_area import PlotOptionsDialog, PlotsDialog
from hfoct.live_view.plots import PeakTracePlot
from hfoct.live_view.processing_panel import CaptureDialog, background_text
from hfoct.live_view.view import peak_text, stats_text
from hfoct.processing import ProcessingConfig
from tests.live_view.conftest import wait_state
from tests.spectrometer.qt_helpers import WAIT_MS

State = LiveViewSession.State


@pytest.fixture
def view(qtbot: QtBot, live: LiveViewSession) -> Iterator[LiveView]:
    """The tab of the live session, shown offscreen."""
    widget = LiveView(live)
    qtbot.addWidget(widget)
    widget.resize(1200, 800)
    widget.show()
    yield widget


def test_fonts_are_loaded(qtbot: QtBot) -> None:
    """QT_QPA_FONTDIR gives the offscreen platform real fonts (no boxes)."""
    assert len(QFontDatabase.families()) > 10


def test_view_draws_and_acknowledges(
    qtbot: QtBot, view: LiveView, live: LiveViewSession
) -> None:
    """Start from the button: frames are drawn and the credits come back."""
    qtbot.mouseClick(view.stats_bar.start_button, Qt.MouseButton.LeftButton)
    wait_state(qtbot, live, State.RUNNING)
    assert view.stats_bar.start_button.text() == "■ Detener"
    qtbot.waitUntil(
        lambda: live.stats is not None and live.stats.achieved_hz is not None,
        timeout=WAIT_MS,
    )
    assert "Real" in view.stats_bar.stats_label.text()
    assert view.stats_bar.peak_label.text().startswith("Pico")
    trace = next(p for p in view.plot_area.plots if isinstance(p, PeakTracePlot))
    assert len(trace.buffer) > 0
    qtbot.mouseClick(view.stats_bar.start_button, Qt.MouseButton.LeftButton)
    wait_state(qtbot, live, State.IDLE)


def test_axes_have_no_si_prefix(view: LiveView) -> None:
    """The axes keep their fixed unit: no «kµm» nor «kcuentas»."""
    for plot in view.plot_area.plots:
        for name in ("left", "bottom"):
            axis = plot.item.getAxis(name)
            assert not axis.autoSIPrefix
            assert "k" not in axis.labelUnitPrefix


def test_rate_box_sets_the_rate(view: LiveView, live: LiveViewSession) -> None:
    """The rate field calls set_refresh_rate() and shows the period."""
    view.stats_bar.rate_box.setValue(10.0)
    assert live.config.refresh_rate_hz == 10.0
    assert view.stats_bar.period_label.text() == "(cada 100 ms)"


def test_pause_dims_the_plots(
    qtbot: QtBot, view: LiveView, live: LiveViewSession
) -> None:
    """In PAUSED the plots show the reason and are dimmed."""
    live.processing.set_wavelength_axis(None)
    live.start()
    assert live.state is State.PAUSED
    box = view.plot_area.box("raw-1")
    assert live.pause_text in box.title_label.text()
    assert box.plot.item.opacity() < 1
    assert view.stats_bar.start_button.text() == "■ Detener"


def test_failing_plot_is_disabled(
    qtbot: QtBot, view: LiveView, live: LiveViewSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plot whose update() raises is disabled; the others go on."""
    box = view.plot_area.box("transform-1")

    def broken(_frame: object) -> None:
        raise RuntimeError("roto")

    monkeypatch.setattr(box.plot, "update", broken)
    live.start()
    trace = next(p for p in view.plot_area.plots if isinstance(p, PeakTracePlot))
    qtbot.waitUntil(lambda: len(trace.buffer) > 300, timeout=WAIT_MS)
    assert box.failed
    assert "Error: ver registro" in box.title_label.text()


def test_plots_dialog_hides_and_reorders(view: LiveView, live: LiveViewSession) -> None:
    """The dialog hides a plot and moves another up; the area follows."""
    dialog = PlotsDialog(live, view)
    dialog.list.item(0).setCheckState(Qt.CheckState.Unchecked)  # raw
    dialog.list.setCurrentRow(2)  # peak trace
    dialog.move_up()
    dialog.accept()
    assert [s.slot_id for s in live.config.visible_plots()] == [
        "peak_trace-1",
        "transform-1",
    ]
    assert [type(p).kind for p in view.plot_area.plots] == ["peak_trace", "transform"]


def test_plot_options_dialog(view: LiveView, live: LiveViewSession) -> None:
    """The «⚙» dialog applies the options of its plot."""
    dialog = PlotOptionsDialog(live, "peak_trace-1", view)
    spin = dialog.form.findChild(object, "window_s")
    spin.setValue(12.5)
    dialog.accept()
    assert live.config.slot("peak_trace-1").options.window_s == 12.5
    assert "12,5" in view.plot_area.box("peak_trace-1").title_label.text()


def test_processing_panel_applies_the_band(
    view: LiveView, live: LiveViewSession
) -> None:
    """Typing a band and «Aplicar» change the processing configuration."""
    panel = view.processing_panel
    panel.min_auto.setChecked(False)
    panel.min_box.setValue(100.0)  # µm
    panel.max_auto.setChecked(False)
    panel.max_box.setValue(600.0)
    assert live.editor.dirty
    assert panel.apply_button.isEnabled()
    panel.apply_button.click()
    config = live.processing.config
    assert config.min_opd_nm == pytest.approx(100_000.0)
    assert config.max_opd_nm == pytest.approx(600_000.0)
    assert not panel.apply_button.isEnabled()
    assert "Paso" in panel.derived_label.text()


def test_processing_panel_marks_the_issue(view: LiveView) -> None:
    """An invalid band marks its field and disables «Aplicar»."""
    panel = view.processing_panel
    panel.min_auto.setChecked(False)
    panel.min_box.setValue(600.0)
    panel.max_auto.setChecked(False)
    panel.max_box.setValue(100.0)  # below the minimum
    assert panel.issue_label.text()
    assert not panel.apply_button.isEnabled()
    assert "border" in panel.max_box.styleSheet()


def test_step_mode_makes_the_band_explicit(
    view: LiveView, live: LiveViewSession
) -> None:
    """Switching to «paso» fixes the band with the resolved values."""
    panel = view.processing_panel
    panel.step_radio.setChecked(True)
    draft = live.editor.draft
    assert draft.discretization == "step"
    assert draft.min_opd_nm is not None
    assert draft.max_opd_nm is not None
    panel.step_box.setValue(2000.0)
    panel.apply_button.click()
    assert live.processing.resolved.opd_step_nm <= 2000.0


def test_reference_mode_needs_a_background(view: LiveView) -> None:
    """«Referencia» is disabled until there is a background."""
    box = view.processing_panel.background_box
    index = box.mode_box.findData("reference")
    assert not box.mode_box.model().item(index).isEnabled()
    assert background_text(None) == "Fondo: sin capturar"


def test_capture_dialog(qtbot: QtBot, view: LiveView, live: LiveViewSession) -> None:
    """The dialog captures, activates the subtraction and closes."""
    live.start()
    wait_state(qtbot, live, State.RUNNING)
    dialog = view.open_capture_dialog()
    dialog.blocks_box.setValue(2)
    with qtbot.waitSignal(dialog.finished, timeout=WAIT_MS) as closed:
        dialog.start_capture()
    assert closed.args == [1]  # accepted
    assert live.processing.background is not None
    assert live.processing.config.background_mode == "reference"
    assert "Destapa" in view.stats_bar.state_label.text()
    box = view.processing_panel.background_box
    assert box.mode_box.currentData() == "reference"
    assert "1 líneas" not in box.background_label.text()


def test_capture_dialog_outside_running(view: LiveView) -> None:
    """Capturing while stopped shows the error in the dialog."""
    dialog = CaptureDialog(view.session, view)
    dialog.start_capture()
    assert "en marcha" in dialog.error_label.text()


def test_notice_bar_actions_and_dismiss(
    qtbot: QtBot, view: LiveView, live: LiveViewSession
) -> None:
    """Notices show with their button; «×» hides one until it changes."""
    live.processing.set_config(
        replace(live.processing.config, min_opd_nm=1000.0)  # below the DC floor: W2
    )
    bar = view.notice_bar
    assert any(n.kind is NoticeKind.PROCESSING for n in bar.shown)
    assert bar.rows
    notice = bar.shown[0]
    bar._dismiss(notice)
    assert notice not in bar.shown
    view.run_action(
        Notice(NoticeKind.EDGE_UPPER, Severity.WARNING, "x", NoticeAction.EDIT_BAND)
    )
    assert not view.processing_panel.max_auto.isChecked()


def test_texts() -> None:
    """Stats and peak texts use the Spanish number format."""
    stats = LiveStats(
        target_hz=20.0,
        achieved_hz=19.74,
        processing_ms=31.2,
        processing_p95_ms=45.0,
        gui_ms=9.0,
        age_ms=48.0,
        coverage=0.2,
        below_target=True,
    )
    text = stats_text(stats)
    assert "19,7 Hz" in text
    assert "(p95 45)" in text
    assert "cobertura 20 %" in text
    assert stats_text(None) == ""
    assert peak_text(None) == ""
    assert ProcessingConfig().background_mode == "none"

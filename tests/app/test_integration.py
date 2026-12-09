"""End-to-end integration tests of MainWindow with pytest-qt and the simulator."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from hfoct.acquisition import (
    AcquisitionPreferences,
    BackgroundOptions,
    ExplicitLineTimes,
    FixedLines,
    MeasurementConfig,
    SaveOptions,
    load_measurement,
)
from hfoct.app import AppPreferences, MainWindow, save_preferences
from hfoct.app import window as window_module
from hfoct.live_view import LiveViewConfig, LiveViewSession
from hfoct.processing import ProcessingConfig
from hfoct.spectrometer import (
    SensorSettings,
    SimulatedDriver,
    SimulationModel,
    SpectrometerPreferences,
    SpectrometerSession,
    VirtualClock,
)
from tests.acquisition.qt_helpers import GatedDriver
from tests.spectrometer.qt_helpers import WAIT_MS


@pytest.fixture
def window_factory(
    qtbot: QtBot, tmp_path: Path
) -> Iterator[object]:
    """Create MainWindow instances and ensure every one closes cleanly."""
    created: list[MainWindow] = []

    def make(
        driver: object | None = None,
        *,
        sim: bool = True,
        preferences_path: Path | None = None,
    ) -> MainWindow:
        win = MainWindow(
            driver if driver is not None else SimulatedDriver(seed=1),
            sim=sim,
            preferences_path=preferences_path or (tmp_path / "prefs.json"),
            presets_dir=tmp_path / "presets",
        )
        created.append(win)
        qtbot.addWidget(win)
        win.resize(1200, 800)
        win.show()
        return win

    yield make
    for win in created:
        if not win._closed:  # noqa: SLF001
            win.close()


def test_sim_auto_connects_and_real_mode_waits(
    qtbot: QtBot, window_factory: object, tmp_path: Path
) -> None:
    """With --sim it connects automatically; without --sim it stays disconnected."""
    sim_win: MainWindow = window_factory(sim=True)
    qtbot.waitUntil(
        lambda: (
            sim_win.spectrometer.state is SpectrometerSession.State.CONNECTED
            and "Conectado a sim" in sim_win.status_label.text()
        ),
        timeout=WAIT_MS,
    )

    prefs_path = tmp_path / "real_prefs.json"
    save_preferences(
        AppPreferences(spectrometer=SpectrometerPreferences(camera_id="sim")),
        prefs_path,
    )
    real_win: MainWindow = window_factory(sim=False, preferences_path=prefs_path)
    qtbot.waitUntil(
        lambda: real_win.spectrometer_panel.camera_box.currentText() == "sim",
        timeout=WAIT_MS,
    )
    assert real_win.spectrometer.state is SpectrometerSession.State.DISCONNECTED
    assert "Desconectado" in real_win.status_label.text()


def test_live_view_pauses_during_measurement_and_resumes(
    qtbot: QtBot, window_factory: object, tmp_path: Path
) -> None:
    """Starting a measurement preempts LiveView, locks the panel and resumes."""
    win: MainWindow = window_factory(sim=True)
    qtbot.waitUntil(
        lambda: win.spectrometer.state is SpectrometerSession.State.CONNECTED,
        timeout=WAIT_MS,
    )

    # Start live view and verify frames and Hz in status bar.
    win.live_view_tab.stats_bar.start_button.click()
    qtbot.waitUntil(
        lambda: win.live_view.state is LiveViewSession.State.RUNNING,
        timeout=WAIT_MS,
    )
    qtbot.waitUntil(
        lambda: (
            win.live_view.stats is not None
            and win.live_view.stats.achieved_hz is not None
        ),
        timeout=WAIT_MS,
    )
    assert "vista en vivo" in win.status_label.text()
    assert "Hz" in win.status_label.text()

    # Switch to Medición tab: live view keeps running.
    win.tabs.setCurrentWidget(win.measurement_tab)
    assert win.live_view.state is LiveViewSession.State.RUNNING

    # Run a short measurement without background prompts.
    win.acquisition.set_data_root(tmp_path / "datos")
    win.acquisition.set_config(
        MeasurementConfig(
            name="e2e-integracion",
            sweep=ExplicitLineTimes((100.0, 200.0)),
            length=FixedLines(100),
            save=SaveOptions(peaks=False),
            background=BackgroundOptions(capture=False),
        )
    )
    with qtbot.waitSignal(win.acquisition.finished, timeout=WAIT_MS) as blocker:
        win.measurement_tab.config_view.start_button.click()
        qtbot.waitUntil(
            lambda: win.live_view.state is LiveViewSession.State.PAUSED,
            timeout=WAIT_MS,
        )
    summary = blocker.args[0]
    assert summary.folder is not None
    loaded = load_measurement(summary.folder)
    assert loaded.n_takes == 2

    # After finishing, live view resumes automatically and delivers new frames.
    qtbot.waitUntil(
        lambda: win.live_view.state is LiveViewSession.State.RUNNING,
        timeout=WAIT_MS,
    )
    assert not win.spectrometer.settings_locked


def test_all_four_error_signals_reach_status_bar(
    qtbot: QtBot,
    window_factory: object,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ErrorOccurred from all four sessions reaches the status bar and log."""
    prefs_path = tmp_path / "s4_prefs.json"
    # S4: background_mode="reference" triggers ProcessingSession.errorOccurred.
    save_preferences(
        AppPreferences(processing=ProcessingConfig(background_mode="reference")),
        prefs_path,
    )
    with caplog.at_level(logging.WARNING):
        win: MainWindow = window_factory(sim=True, preferences_path=prefs_path)
        qtbot.waitUntil(
            lambda: "fondo de referencia" in win.statusBar().currentMessage(),
            timeout=WAIT_MS,
        )
        assert "Procesamiento" in caplog.text

        win.spectrometer.errorOccurred.emit("Error de espectrómetro de prueba")
        assert win.statusBar().currentMessage() == "Error de espectrómetro de prueba"

        win.live_view.errorOccurred.emit("Error de vista en vivo de prueba")
        assert win.statusBar().currentMessage() == "Error de vista en vivo de prueba"

        win.acquisition.errorOccurred.emit("Error de adquisición de prueba")
        assert win.statusBar().currentMessage() == "Error de adquisición de prueba"

    assert "Espectrómetro" in caplog.text
    assert "Vista en vivo" in caplog.text
    assert "Adquisición" in caplog.text


def test_async_close_during_measurement(
    qtbot: QtBot,
    window_factory: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closing during a measurement asks, cancels, waits finished, and shuts down."""
    driver = GatedDriver(
        SimulationModel(noise_counts=0.0), clock=VirtualClock(100.0), seed=1
    )
    prefs_path = tmp_path / "async_close_prefs.json"
    win: MainWindow = window_factory(
        driver=driver, sim=True, preferences_path=prefs_path
    )
    qtbot.waitUntil(
        lambda: win.spectrometer.state is SpectrometerSession.State.CONNECTED,
        timeout=WAIT_MS,
    )

    win.live_view.start()
    qtbot.waitUntil(
        lambda: win.live_view.state is LiveViewSession.State.RUNNING,
        timeout=WAIT_MS,
    )

    win.acquisition.set_data_root(tmp_path / "datos")
    win.acquisition.set_config(
        MeasurementConfig(
            name="cierre-async",
            sweep=ExplicitLineTimes((100.0, 200.0)),
            length=FixedLines(100),
            save=SaveOptions(peaks=False),
            background=BackgroundOptions(capture=False),
        )
    )
    driver.hold_at(1)
    win.acquisition.start()
    qtbot.waitUntil(driver.waiting.is_set, timeout=WAIT_MS)

    # 1) User says No -> window stays open and measurement continues.
    monkeypatch.setattr(window_module, "ask_close_confirmation", lambda _p: False)
    win.close()
    assert win.isVisible()
    assert not win._closing  # noqa: SLF001

    # 2) User says Yes -> ignores immediate close, cancels, shows closing status.
    monkeypatch.setattr(window_module, "ask_close_confirmation", lambda _p: True)
    win.close()
    assert win.isVisible()
    assert win._closing  # noqa: SLF001
    assert window_module.CLOSING_MESSAGE in win.status_label.text()

    with qtbot.waitSignal(win.closed, timeout=WAIT_MS):
        driver.gate.set()

    assert not win.isVisible()
    assert win.spectrometer.state is SpectrometerSession.State.DISCONNECTED
    assert prefs_path.is_file()


def test_startup_with_invalid_preferences(
    qtbot: QtBot,
    window_factory: object,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Corrupted JSON or one invalid section starts cleanly and logs a warning."""
    corrupt_path = tmp_path / "corrupt.json"
    corrupt_path.write_text("{bad json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        win1: MainWindow = window_factory(sim=True, preferences_path=corrupt_path)
    qtbot.waitUntil(
        lambda: win1.spectrometer.state is SpectrometerSession.State.CONNECTED,
        timeout=WAIT_MS,
    )
    assert "preferencias" in caplog.text.lower()
    win1.close()

    partial_path = tmp_path / "partial_bad.json"
    partial_path.write_text(
        '{"format_version": 1, "live_view": {"refresh_rate_hz": 999}, '
        '"acquisition": {"operator": "Luis"}}',
        encoding="utf-8",
    )
    win2: MainWindow = window_factory(sim=True, preferences_path=partial_path)
    qtbot.waitUntil(
        lambda: win2.spectrometer.state is SpectrometerSession.State.CONNECTED,
        timeout=WAIT_MS,
    )
    assert win2.live_view.config == LiveViewConfig()
    assert win2.acquisition.preferences.operator == "Luis"


def test_preferences_persist_across_restarts(
    qtbot: QtBot, window_factory: object, tmp_path: Path
) -> None:
    """Settings from all four modules persist across closing and reopening."""
    prefs_path = tmp_path / "persist.json"
    data_root = tmp_path / "mediciones"
    win1: MainWindow = window_factory(sim=True, preferences_path=prefs_path)
    qtbot.waitUntil(
        lambda: win1.spectrometer.state is SpectrometerSession.State.CONNECTED,
        timeout=WAIT_MS,
    )

    new_settings = SensorSettings(150, 200, 60, 120)
    with qtbot.waitSignal(win1.spectrometer.settingsChanged, timeout=WAIT_MS):
        win1.spectrometer.request_settings(new_settings)
    win1.processing.set_config(
        ProcessingConfig(min_opd_nm=200_000.0, max_opd_nm=400_000.0, length_opd=1024)
    )
    win1.live_view.set_refresh_rate(12.5)
    win1.acquisition.set_data_root(data_root)
    win1.acquisition.set_config(
        MeasurementConfig(sweep=ExplicitLineTimes((120.0,)), operator="Sofía")
    )

    with qtbot.waitSignal(win1.closed, timeout=WAIT_MS):
        win1.close()
    assert prefs_path.is_file()

    win2: MainWindow = window_factory(sim=True, preferences_path=prefs_path)
    qtbot.waitUntil(
        lambda: win2.spectrometer.state is SpectrometerSession.State.CONNECTED,
        timeout=WAIT_MS,
    )
    assert win2.spectrometer.settings == new_settings
    assert win2.processing.config.min_opd_nm == 200_000.0
    assert win2.processing.config.length_opd == 1024
    assert win2.live_view.config.refresh_rate_hz == 12.5
    assert win2.acquisition.data_root == str(data_root)
    assert win2.acquisition.config.operator == "Sofía"
    assert isinstance(
        win2.acquisition.preferences, AcquisitionPreferences
    )

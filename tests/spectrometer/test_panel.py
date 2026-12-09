"""Tests of SpectrometerPanel with pytest-qt and the simulator.

Enabling of the controls by state and lock, the validation message and the
derived values of the draft, and «Aplicar» calling ``request_settings()``.
"""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    Calibration,
    SensorSettings,
    SimulatedDriver,
    SpectrometerPanel,
    SpectrometerSession,
)
from hfoct.spectrometer.panel import calibration_text, derived_text, owner_text
from tests.spectrometer.helpers import Worker
from tests.spectrometer.qt_helpers import WAIT_MS, connect_session

State = SpectrometerSession.State
FAST = SensorSettings(187, 255, 40, 50)


@pytest.fixture
def session(qtbot: QtBot, driver: SimulatedDriver) -> Iterator[SpectrometerSession]:
    """A disconnected session on the simulator; shut down at the end."""
    session = SpectrometerSession(driver)
    yield session
    session.shutdown(timeout_s=1.0)


@pytest.fixture
def panel(qtbot: QtBot, session: SpectrometerSession) -> SpectrometerPanel:
    """The panel of the session, with the camera list loaded."""
    panel = SpectrometerPanel(session)
    qtbot.addWidget(panel)
    with qtbot.waitSignal(session.camerasChanged, timeout=WAIT_MS):
        qtbot.mouseClick(panel.refresh_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.camera_box.count() == 1)
    return panel


def set_draft(panel: SpectrometerPanel, settings: SensorSettings) -> None:
    """Type the four fields of the draft."""
    panel.gain_box.setValue(settings.gain)
    panel.offset_box.setValue(settings.offset)
    panel.integration_box.setValue(settings.integration_time_us)
    panel.line_time_box.setValue(settings.line_time_us)


def setting_boxes_enabled(panel: SpectrometerPanel) -> list[bool]:
    """Whether each of the four fields is enabled."""
    boxes = (panel.gain_box, panel.offset_box, panel.integration_box)
    return [box.isEnabled() for box in (*boxes, panel.line_time_box)]


def test_initial_state(panel: SpectrometerPanel) -> None:
    """Disconnected: camera list, «Conectar», the draft and no owner."""
    assert panel.camera_box.currentText() == "sim"
    assert panel.camera_box.isEnabled()
    assert panel.connect_button.text() == "Conectar"
    assert panel.connect_button.isEnabled()
    assert panel.status_label.text() == "● Desconectado"
    assert panel.draft() == DEFAULT_SETTINGS
    assert panel.derived_label.text() == "10 kHz · 12 bit · bloque 10 ms"
    assert all(setting_boxes_enabled(panel))
    assert not panel.apply_button.isEnabled()  # the draft is what holds
    assert panel.calibration_label.text() == "Calibración: —"
    assert panel.owner_label.text() == "En uso por: —"


def test_connect_without_cameras_is_disabled(
    qtbot: QtBot, session: SpectrometerSession
) -> None:
    """With an empty camera list there is nothing to connect."""
    panel = SpectrometerPanel(session)
    qtbot.addWidget(panel)
    assert panel.camera_box.count() == 0
    assert not panel.connect_button.isEnabled()


def test_controls_follow_the_connection(
    qtbot: QtBot, panel: SpectrometerPanel, session: SpectrometerSession
) -> None:
    """Connecting and disconnecting change the button, the state and the labels."""
    qtbot.mouseClick(panel.connect_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: session.state is State.CONNECTED, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: panel.connect_button.text() == "Desconectar")
    qtbot.waitUntil(panel.connect_button.isEnabled)
    assert panel.status_label.text() == "● Conectado · Cobra SRC (simulado)"
    assert not panel.camera_box.isEnabled()
    assert not panel.refresh_button.isEnabled()
    assert panel.calibration_label.text() == "Calibración: sin fuente (!)"
    assert all(setting_boxes_enabled(panel))

    qtbot.mouseClick(panel.connect_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: session.state is State.DISCONNECTED, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: panel.connect_button.text() == "Conectar")
    assert panel.status_label.text() == "● Desconectado"
    assert panel.camera_box.isEnabled()
    assert panel.connect_button.isEnabled()
    assert panel.calibration_label.text() == "Calibración: —"


def test_lock_disables_the_settings_and_the_disconnection(
    qtbot: QtBot, panel: SpectrometerPanel, session: SpectrometerSession
) -> None:
    """A measurement locks the fields, «Aplicar» and «Desconectar»."""
    connect_session(qtbot, session)
    qtbot.waitUntil(panel.connect_button.isEnabled)
    reservation = Worker(
        lambda: session.reserve("acquisition", lock_settings=True)
    ).result()
    qtbot.waitUntil(lambda: not panel.gain_box.isEnabled())
    assert not any(setting_boxes_enabled(panel))
    assert not panel.apply_button.isEnabled()
    assert not panel.connect_button.isEnabled()
    qtbot.waitUntil(lambda: panel.owner_label.text() == "En uso por: medición")
    reservation.release()
    qtbot.waitUntil(panel.gain_box.isEnabled)
    assert all(setting_boxes_enabled(panel))
    assert panel.connect_button.isEnabled()
    qtbot.waitUntil(lambda: panel.owner_label.text() == "En uso por: —")


def test_validation_message(panel: SpectrometerPanel) -> None:
    """A draft that breaks int ≤ ltm − 2 shows why and cannot be applied."""
    panel.integration_box.setValue(99)  # ltm is 100
    assert panel.validation_label.isVisibleTo(panel)
    assert "(!)" in panel.validation_label.text()
    assert "2" in panel.validation_label.text()
    assert panel.derived_label.text() == "—"
    assert not panel.apply_button.isEnabled()
    panel.integration_box.setValue(98)
    assert not panel.validation_label.isVisibleTo(panel)
    assert panel.validation_label.text() == ""
    assert panel.apply_button.isEnabled()


def test_derived_values_follow_the_draft(panel: SpectrometerPanel) -> None:
    """Line rate, bit depth and block period of the draft."""
    set_draft(panel, SensorSettings(187, 255, 23, 25))
    assert panel.derived_label.text() == "40 kHz · 10 bit · bloque 2,5 ms"
    set_draft(panel, SensorSettings(187, 255, 90, 65_535))
    assert panel.derived_label.text() == "15,3 Hz · 12 bit · bloque 6,55 s"


def test_apply_calls_request_settings(
    qtbot: QtBot,
    panel: SpectrometerPanel,
    session: SpectrometerSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Aplicar» and Enter send the draft; nothing else does."""
    requests: list[SensorSettings] = []
    monkeypatch.setattr(session, "request_settings", requests.append)
    set_draft(panel, FAST)
    assert requests == []
    qtbot.mouseClick(panel.apply_button, Qt.MouseButton.LeftButton)
    assert requests == [FAST]
    qtbot.keyClick(panel.gain_box, Qt.Key.Key_Return)
    assert requests == [FAST, FAST]


def test_applied_settings_return_to_the_fields(
    qtbot: QtBot, panel: SpectrometerPanel, session: SpectrometerSession
) -> None:
    """Connected, the fields show what was applied after settingsChanged."""
    connect_session(qtbot, session)
    set_draft(panel, FAST)
    qtbot.mouseClick(panel.apply_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: session.settings == FAST, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not panel.apply_button.isEnabled())
    assert panel.draft() == FAST
    panel.gain_box.setValue(10)
    assert panel.apply_button.isEnabled()
    session.request_settings(FAST)  # settingsChanged is not emitted: no change
    with qtbot.waitSignal(session.settingsChanged, timeout=WAIT_MS):
        session.request_settings(DEFAULT_SETTINGS)
    qtbot.waitUntil(lambda: panel.draft() == DEFAULT_SETTINGS)


def test_texts() -> None:
    """Owner names and calibration lines in Spanish."""
    assert owner_text("live_view") == "vista en vivo"
    assert owner_text("acquisition") == "medición"
    assert owner_text("script") == "script"
    assert owner_text(None) == "—"
    assert derived_text(DEFAULT_SETTINGS, 100) == "10 kHz · 12 bit · bloque 10 ms"
    assert derived_text(SensorSettings(0, 0, 40, 42), 100) == (
        "23,81 kHz · 11 bit · bloque 4,2 ms"
    )


def test_calibration_with_a_source(qtbot: QtBot, driver: SimulatedDriver) -> None:
    """A calibration with source and date shows both."""
    calibration = Calibration((794.0, 0.04), source="Wasatch, USB", date="2026-11-30")
    session = SpectrometerSession(driver, calibration=calibration)
    try:
        connect_session(qtbot, session)
        assert calibration_text(session.info) == (
            "Calibración: Wasatch, USB (2026-11-30)"
        )
    finally:
        session.shutdown(timeout_s=1.0)

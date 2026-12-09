"""View of the spectrometer: connection, sensor settings and who uses it.

The panel shows the properties of :class:`SpectrometerSession`, edits a draft
of the settings and calls the session methods. It holds no logic of its own
beyond validating the draft with ``SensorSettings``.
"""

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from hfoct.spectrometer.calibration import default_calibration
from hfoct.spectrometer.errors import InvalidSettingsError, SpectrometerError
from hfoct.spectrometer.session import SpectrometerSession
from hfoct.spectrometer.settings import (
    GAIN_RANGE,
    INTEGRATION_TIME_RANGE_US,
    LINE_TIME_RANGE_US,
    OFFSET_RANGE,
    SensorSettings,
)
from hfoct.spectrometer.types import SpectrometerInfo

logger = logging.getLogger(__name__)

# Lines per block before connecting: the value of the current camera file.
DEFAULT_LINES_PER_FRAME = 100
KHZ = 1000.0
MS_PER_S = 1000.0

OWNER_NAMES = {
    "live_view": "vista en vivo",
    "acquisition": "medición",
    "spectrometer": "desconexión",
}
STATE_TEXT = {
    SpectrometerSession.State.DISCONNECTED: "Desconectado",
    SpectrometerSession.State.CONNECTING: "Conectando…",
    SpectrometerSession.State.CONNECTED: "Conectado",
    SpectrometerSession.State.FAULTED: "Error: reconectar",
    SpectrometerSession.State.DISCONNECTING: "Desconectando…",
}


def owner_text(owner: str | None) -> str:
    """Translate a reservation owner for the user.

    Args:
        owner: Owner name, or ``None`` if free.

    Returns:
        ``"vista en vivo"``, ``"medición"``, the name itself for other
        owners, or ``"—"`` if free.

    """
    if owner is None:
        return "—"
    return OWNER_NAMES.get(owner, owner)


def _number(value: float, decimals: int) -> str:
    """Format with a decimal comma and without trailing zeros."""
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def derived_text(settings: SensorSettings, lines_per_frame: int) -> str:
    """Line rate, bit depth and block period, as the panel shows them.

    Args:
        settings: Settings of the draft.
        lines_per_frame: Lines per block (``L``).

    Returns:
        For example ``"10 kHz · 12 bit · bloque 10 ms"``.

    """
    rate_hz = settings.line_rate_hz
    rate = (
        f"{_number(rate_hz / KHZ, 2)} kHz"
        if rate_hz >= KHZ
        else f"{_number(rate_hz, 1)} Hz"
    )
    block_s = settings.block_period_s(lines_per_frame)
    block = (
        f"{_number(block_s * MS_PER_S, 2)} ms"
        if block_s < 1
        else f"{_number(block_s, 2)} s"
    )
    return f"{rate} · {settings.bit_depth} bit · bloque {block}"


def calibration_text(info: SpectrometerInfo | None) -> str:
    """Source and date of the calibration, or a warning for the default one.

    Args:
        info: Connected spectrometer, or ``None``.

    Returns:
        The text of the «Calibración» line.

    """
    if info is None:
        return "Calibración: —"
    default = default_calibration()
    if (
        info.calibration_source == default.source
        and info.calibration == default.coefficients_nm
    ):
        return "Calibración: sin fuente (!)"
    date = f" ({info.calibration_date})" if info.calibration_date else ""
    return f"Calibración: {info.calibration_source}{date}"


class _SettingBox(QSpinBox):
    """Spin box that reports Enter, to apply the draft from the keyboard."""

    returnPressed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Emit ``returnPressed`` on Enter; otherwise behave as a spin box."""
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.returnPressed.emit()
            return
        super().keyPressEvent(event)


class SpectrometerPanel(QWidget):
    """Left panel of the main window: camera, settings and state.

    The four fields edit a draft; «Aplicar» (or Enter) sends it with
    ``request_settings()``, and the fields go back to the applied values with
    ``settingsChanged``.
    """

    def __init__(
        self, session: SpectrometerSession, parent: QWidget | None = None
    ) -> None:
        """Build the panel and follow the session.

        Args:
            session: The spectrometer session it shows and drives.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._build_widgets()
        self._build_layout()
        self._connect_signals()
        self._on_cameras_changed(session.cameras)
        self._show_settings(session.settings)
        self._on_info_changed(session.info)
        self._on_owner_changed(session.owner)
        self._on_state_changed(session.state)

    def _build_widgets(self) -> None:
        self.camera_box = QComboBox()
        self.refresh_button = QToolButton()
        self.refresh_button.setText("Act.")
        self.refresh_button.setToolTip("Actualizar la lista de cámaras")
        self.connect_button = QPushButton("Conectar")
        self.status_label = QLabel()
        self.gain_box = self._setting_box(GAIN_RANGE)
        self.offset_box = self._setting_box(OFFSET_RANGE)
        self.integration_box = self._setting_box(INTEGRATION_TIME_RANGE_US)
        self.line_time_box = self._setting_box(LINE_TIME_RANGE_US)
        self.derived_label = QLabel()
        self.validation_label = QLabel()
        self.validation_label.setWordWrap(True)
        self.validation_label.setStyleSheet("color: #b00020;")
        self.apply_button = QPushButton("Aplicar")
        self.calibration_label = QLabel()
        self.calibration_label.setWordWrap(True)
        self.owner_label = QLabel()

    def _build_layout(self) -> None:
        camera_row = QHBoxLayout()
        camera_row.addWidget(QLabel("Cámara"))
        camera_row.addWidget(self.camera_box, 1)
        camera_row.addWidget(self.refresh_button)
        form = QFormLayout()
        form.addRow("Ganancia", self.gain_box)
        form.addRow("Offset", self.offset_box)
        form.addRow("T. integr. µs", self.integration_box)
        form.addRow("T. línea µs", self.line_time_box)
        group = QGroupBox("Espectrómetro")
        inner = QVBoxLayout(group)
        inner.addLayout(camera_row)
        inner.addWidget(self.connect_button)
        inner.addWidget(self.status_label)
        inner.addLayout(form)
        for widget in (
            self.derived_label,
            self.validation_label,
            self.apply_button,
            self.calibration_label,
            self.owner_label,
        ):
            inner.addWidget(widget)
        inner.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(group)

    def _connect_signals(self) -> None:
        self.refresh_button.clicked.connect(self._on_refresh)
        self.connect_button.clicked.connect(self._on_connect_clicked)
        self.apply_button.clicked.connect(self.apply)
        self.camera_box.currentIndexChanged.connect(self._update_enabled)
        for box in self._boxes():
            box.valueChanged.connect(self._on_draft_edited)
            box.returnPressed.connect(self.apply)
        session = self._session
        session.stateChanged.connect(self._on_state_changed)
        session.camerasChanged.connect(self._on_cameras_changed)
        session.infoChanged.connect(self._on_info_changed)
        session.settingsChanged.connect(self._on_settings_changed)
        session.ownerChanged.connect(self._on_owner_changed)
        session.settingsLockedChanged.connect(self._update_enabled)

    # -- draft -------------------------------------------------------------------

    @staticmethod
    def _setting_box(limits: tuple[int, int]) -> _SettingBox:
        box = _SettingBox()
        box.setRange(*limits)
        box.setKeyboardTracking(True)
        box.setAlignment(Qt.AlignmentFlag.AlignRight)
        return box

    def _boxes(self) -> tuple[_SettingBox, ...]:
        return (
            self.gain_box,
            self.offset_box,
            self.integration_box,
            self.line_time_box,
        )

    def draft(self) -> SensorSettings:
        """Return the settings of the four fields.

        Returns:
            The draft as ``SensorSettings``.

        Raises:
            InvalidSettingsError: If the draft breaks a rule of A1.

        """
        return SensorSettings(
            gain=self.gain_box.value(),
            offset=self.offset_box.value(),
            integration_time_us=self.integration_box.value(),
            line_time_us=self.line_time_box.value(),
        )

    def _draft_or_violations(self) -> SensorSettings | tuple[str, ...]:
        try:
            return self.draft()
        except InvalidSettingsError as error:
            return error.violations

    def apply(self) -> None:
        """Send the draft with ``request_settings()``, if it is valid."""
        if not self.apply_button.isEnabled():
            return
        draft = self._draft_or_violations()
        if not isinstance(draft, SensorSettings):
            return
        try:
            self._session.request_settings(draft)
        except (SpectrometerError, RuntimeError) as error:
            self.validation_label.setText(f"(!) {error}")
            self.validation_label.setVisible(True)

    def _show_settings(self, settings: SensorSettings) -> None:
        values = (
            settings.gain,
            settings.offset,
            settings.integration_time_us,
            settings.line_time_us,
        )
        for box, value in zip(self._boxes(), values, strict=True):
            box.blockSignals(True)  # noqa: FBT003
            box.setValue(value)
            box.blockSignals(False)  # noqa: FBT003
        self._on_draft_edited()

    def _lines_per_frame(self) -> int:
        info = self._session.info
        return info.lines_per_frame if info is not None else DEFAULT_LINES_PER_FRAME

    def _on_draft_edited(self) -> None:
        draft = self._draft_or_violations()
        if isinstance(draft, SensorSettings):
            self.derived_label.setText(derived_text(draft, self._lines_per_frame()))
            self.validation_label.clear()
            self.validation_label.setVisible(False)
        else:
            self.derived_label.setText("—")
            self.validation_label.setText("\n".join(f"(!) {v}" for v in draft))
            self.validation_label.setVisible(True)
        self._update_enabled()

    # -- session -------------------------------------------------------------------

    def _on_refresh(self) -> None:
        try:
            self._session.refresh_cameras()
        except RuntimeError:
            logger.exception("No se pudo pedir la lista de cámaras")

    def _on_connect_clicked(self) -> None:
        session = self._session
        state = session.state
        try:
            if state is SpectrometerSession.State.DISCONNECTED:
                camera_id = self.camera_box.currentText()
                if camera_id:
                    session.connect_camera(camera_id)
                    self.connect_button.setEnabled(False)
            else:
                session.disconnect_camera()
                self.connect_button.setEnabled(False)
        except (SpectrometerError, RuntimeError) as error:
            logger.warning("No se pudo conectar o desconectar: %s", error)

    def _on_state_changed(self, *_: object) -> None:
        # The session is the source of truth, not the signal argument.
        session = self._session
        state = session.state
        text = STATE_TEXT[state]
        info = session.info
        if state is SpectrometerSession.State.CONNECTED and info is not None:
            text = f"{text} · {info.model}"
        self.status_label.setText(f"● {text}")
        disconnected = state is SpectrometerSession.State.DISCONNECTED
        self.connect_button.setText("Conectar" if disconnected else "Desconectar")
        self._update_enabled()

    def _on_cameras_changed(self, cameras: list) -> None:
        current = self.camera_box.currentText()
        self.camera_box.blockSignals(True)  # noqa: FBT003
        self.camera_box.clear()
        self.camera_box.addItems([str(camera) for camera in cameras])
        if current in cameras:
            self.camera_box.setCurrentText(current)
        self.camera_box.blockSignals(False)  # noqa: FBT003
        self._update_enabled()

    def _on_info_changed(self, info: object) -> None:
        info = self._session.info if info is None else info
        self.calibration_label.setText(
            calibration_text(info if isinstance(info, SpectrometerInfo) else None)
        )
        self._on_draft_edited()
        self._on_state_changed()

    def _on_settings_changed(self, settings: object) -> None:
        if isinstance(settings, SensorSettings):
            self._show_settings(settings)

    def _on_owner_changed(self, owner: object) -> None:
        self.owner_label.setText(
            f"En uso por: {owner_text(owner if isinstance(owner, str) else None)}"
        )
        self._update_enabled()

    def _update_enabled(self, *_: object) -> None:
        session = self._session
        state = session.state
        states = SpectrometerSession.State
        locked = session.settings_locked
        disconnected = state is states.DISCONNECTED
        self.camera_box.setEnabled(disconnected)
        self.refresh_button.setEnabled(disconnected)
        if disconnected:
            can_connect = self.camera_box.count() > 0
        else:
            can_connect = state in {states.CONNECTED, states.FAULTED} and not locked
        self.connect_button.setEnabled(can_connect)
        editable = not locked and state is not states.FAULTED
        for box in self._boxes():
            box.setEnabled(editable)
        draft = self._draft_or_violations()
        self.apply_button.setEnabled(
            editable and isinstance(draft, SensorSettings) and draft != session.settings
        )

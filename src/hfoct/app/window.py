"""Main window: composes the four sessions, status bar and async close."""

import logging
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QTabWidget,
    QWidget,
)

from hfoct.acquisition import AcquisitionSession, MeasurementView
from hfoct.app.preferences import (
    PREFERENCES_FILE_NAME,
    AppPreferences,
    default_config_dir,
    load_preferences,
    save_preferences,
)
from hfoct.live_view import LiveView, LiveViewSession
from hfoct.processing import ProcessingSession
from hfoct.spectrometer import (
    SpectrometerDriver,
    SpectrometerPanel,
    SpectrometerPreferences,
    SpectrometerSession,
)

logger = logging.getLogger(__name__)

WINDOW_TITLE = "hfoct — OCT de dominio de Fourier"
CLOSING_MESSAGE = "Terminando la toma en curso…"
ERROR_TIMEOUT_MS = 10_000
SPLITTER_PANEL_MIN_WIDTH = 250
OWNER_NAMES = {
    "live_view": "vista en vivo",
    "acquisition": "medición",
    "spectrometer": "desconexión",
}


def qt_preferences_path() -> Path:
    """Return ``<AppConfigLocation>/preferences.json`` using Qt's user config dir.

    Returns:
        Path of the JSON preferences file.

    """
    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppConfigLocation
    )
    base = Path(location) if location else default_config_dir()
    return base / PREFERENCES_FILE_NAME


def ask_close_confirmation(parent: QWidget | None) -> bool:
    """Ask the user whether to cancel a measurement in progress and close.

    Tests replace this helper to answer without a modal dialog.

    Args:
        parent: Parent widget for the dialog.

    Returns:
        Whether the user confirmed closing.

    """
    answer = QMessageBox.question(
        parent,
        "Medición en curso",
        "Hay una medición en curso. Si cierras ahora, la medición se cancelará "
        "y se esperará a terminar la toma actual. ¿Cerrar de todas formas?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def _format_hz(value: float) -> str:
    return f"{value:.1f}".replace(".", ",") + " Hz"


class MainWindow(QMainWindow):
    """Main window composing Spectrometer, Processing, LiveView and Acquisition.

    Signals:
        closed(): Emitted after all sessions shut down and preferences are saved.

    """

    closed = Signal()

    def __init__(  # noqa: PLR0913
        self,
        driver: SpectrometerDriver,
        *,
        sim: bool = False,
        preferences_path: Path | None = None,
        presets_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Build the main window, load preferences and compose the four modules.

        Args:
            driver: ``CobraDriver`` or ``SimulatedDriver``.
            sim: Whether running in simulator mode (auto-connects ``"sim"``).
            preferences_path: JSON file for preferences; ``None`` uses
                :func:`qt_preferences_path`.
            presets_dir: Folder for acquisition presets; ``None`` uses the
                session default.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._preferences_path = (
            Path(preferences_path)
            if preferences_path is not None
            else qt_preferences_path()
        )
        prefs, pref_warnings = load_preferences(self._preferences_path)
        self._loaded_preferences = prefs
        self._sim = sim
        self._preferred_camera = prefs.spectrometer.camera_id
        self._camera_selected = False
        self._closing = False
        self._closed = False
        self._last_error_message = ""

        self.spectrometer = SpectrometerSession(
            driver,
            settings=prefs.spectrometer.settings,
            calibration=prefs.spectrometer.calibration_path,
        )
        self.processing = ProcessingSession(self.spectrometer, prefs.processing)
        self.live_view = LiveViewSession(
            self.spectrometer, self.processing, prefs.live_view
        )
        self.acquisition = AcquisitionSession(
            self.spectrometer,
            self.processing,
            prefs.acquisition,
            presets_dir=presets_dir,
        )

        self.setWindowTitle(f"{WINDOW_TITLE} [Simulador]" if sim else WINDOW_TITLE)

        self.spectrometer_panel = SpectrometerPanel(self.spectrometer)
        self.spectrometer_panel.setMinimumWidth(SPLITTER_PANEL_MIN_WIDTH)
        self.tabs = QTabWidget()
        self.live_view_tab = LiveView(self.live_view)
        self.measurement_tab = MeasurementView(self.acquisition)
        self.tabs.addTab(self.live_view_tab, "Vista en vivo")
        self.tabs.addTab(self.measurement_tab, "Medición")

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.spectrometer_panel)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.setCentralWidget(self.splitter)

        self.status_label = QLabel()
        self.statusBar().addPermanentWidget(self.status_label)

        self._connect_signals()
        self._update_status()
        if pref_warnings:
            self.statusBar().showMessage(
                "Se descartaron preferencias inválidas (ver registro).",
                ERROR_TIMEOUT_MS,
            )

        self.spectrometer.refresh_cameras()
        if sim:
            self.spectrometer.connect_camera("sim")

    def _connect_signals(self) -> None:
        for signal in (
            self.spectrometer.stateChanged,
            self.spectrometer.infoChanged,
            self.spectrometer.ownerChanged,
            self.live_view.stateChanged,
            self.live_view.statsChanged,
            self.acquisition.stateChanged,
        ):
            signal.connect(self._update_status)

        self.spectrometer.camerasChanged.connect(self._on_cameras_changed)
        self.spectrometer.errorOccurred.connect(self._on_spectrometer_error)
        self.processing.errorOccurred.connect(self._on_processing_error)
        self.live_view.errorOccurred.connect(self._on_live_view_error)
        self.acquisition.errorOccurred.connect(self._on_acquisition_error)

    # -- status and errors ---------------------------------------------------------

    def _status_text(self) -> str:
        states = SpectrometerSession.State
        state = self.spectrometer.state
        info = self.spectrometer.info
        if state is states.CONNECTED and info is not None:
            parts = [f"Conectado a {info.camera_id}"]
        elif state is states.CONNECTING:
            parts = ["Conectando…"]
        elif state is states.DISCONNECTING:
            parts = ["Desconectando…"]
        elif state is states.FAULTED:
            parts = ["Error de conexión"]
        else:
            parts = ["Desconectado"]

        owner = self.spectrometer.owner
        if self.acquisition.state is AcquisitionSession.State.WAITING_USER:
            parts.append("Medición: esperando al usuario")
        elif owner is not None:
            parts.append(f"En uso por: {OWNER_NAMES.get(owner, owner)}")

        stats = self.live_view.stats
        if (
            self.live_view.state is LiveViewSession.State.RUNNING
            and stats is not None
            and stats.achieved_hz is not None
        ):
            parts.append(_format_hz(stats.achieved_hz))
        return " · ".join(parts)

    @Slot()
    def _update_status(self, *_: object) -> None:
        if self._closing:
            return
        self.status_label.setText(self._status_text())

    @Slot(list)
    def _on_cameras_changed(self, cameras: list[str]) -> None:
        if self._camera_selected or self._sim:
            return
        if self.spectrometer.state is not SpectrometerSession.State.DISCONNECTED:
            return
        if self._preferred_camera and self._preferred_camera in cameras:
            self.spectrometer_panel.camera_box.setCurrentText(self._preferred_camera)
            self._camera_selected = True

    @Slot(str)
    def _on_spectrometer_error(self, message: str) -> None:
        self._report_error("Espectrómetro", message)

    @Slot(str)
    def _on_processing_error(self, message: str) -> None:
        self._report_error("Procesamiento", message)

    @Slot(str)
    def _on_live_view_error(self, message: str) -> None:
        self._report_error("Vista en vivo", message)

    @Slot(str)
    def _on_acquisition_error(self, message: str) -> None:
        self._report_error("Adquisición", message)

    def _report_error(self, source: str, message: str) -> None:
        logger.warning("[%s] %s", source, message)
        self._last_error_message = message
        self.statusBar().showMessage(message, ERROR_TIMEOUT_MS)

    # -- preferences and close -----------------------------------------------------

    def current_preferences(self) -> AppPreferences:
        """Collect the current preferences from all four modules.

        Returns:
            Snapshot ready to persist.

        """
        if self._sim:
            camera_id = self._loaded_preferences.spectrometer.camera_id
        elif self.spectrometer.info is not None:
            camera_id = self.spectrometer.info.camera_id
        else:
            camera_id = (
                self.spectrometer_panel.camera_box.currentText()
                or self._preferred_camera
            )
        return AppPreferences(
            spectrometer=SpectrometerPreferences(
                camera_id=camera_id,
                settings=self.spectrometer.settings,
                calibration_path=self._loaded_preferences.spectrometer.calibration_path,
            ),
            processing=self.processing.config,
            live_view=self.live_view.config,
            acquisition=self.acquisition.preferences,
        )

    def _measurement_in_progress(self) -> bool:
        return self.acquisition.state not in {
            AcquisitionSession.State.IDLE,
            AcquisitionSession.State.FINISHED,
        }

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Shut down sessions cleanly, waiting for any active measurement to finish."""
        if self._closed:
            event.accept()
            return
        if self._closing:
            event.ignore()
            return
        if self._measurement_in_progress():
            event.ignore()
            if not ask_close_confirmation(self):
                return
            if self._measurement_in_progress():
                self._closing = True
                self.centralWidget().setEnabled(False)
                self.status_label.setText(CLOSING_MESSAGE)
                self.statusBar().showMessage(CLOSING_MESSAGE)
                self.live_view.stop()
                self.acquisition.finished.connect(self._on_acquisition_finished_for_close)
                self.acquisition.cancel()
                return
        self._closing = True
        self._finish_close(reclose=False)
        event.accept()

    @Slot(object)
    def _on_acquisition_finished_for_close(self, _summary: object) -> None:
        try:
            self.acquisition.finished.disconnect(self._on_acquisition_finished_for_close)
        except RuntimeError, TypeError:
            logger.debug("Señal finished ya desconectada al cerrar")
        self._finish_close(reclose=True)

    def _finish_close(self, *, reclose: bool) -> None:
        try:
            save_preferences(self.current_preferences(), self._preferences_path)
        except OSError:
            logger.exception("No se pudieron guardar las preferencias")
        self.acquisition.shutdown()
        self.live_view.shutdown()
        self.spectrometer.shutdown()
        self._closed = True
        self.closed.emit()
        if reclose:
            self.close()

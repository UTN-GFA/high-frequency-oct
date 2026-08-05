"""Minimal real-time user interface for the OCT spectrometer.

Displays three synchronized live plots:

1. Raw irradiance versus wavelength (nm) --- the measured interferogram.
2. Fourier-domain spectrum versus optical path difference (µm) --- the
   ``zoom_fft`` output, where each reflector appears as a peak.
3. Dominant OPD versus time over a rolling 5-second window.

Acquisition and Fourier processing run in a worker thread so the event loop
stays responsive at high line rates; the widgets are only touched from the GUI
thread through Qt signals.
"""

import time
from collections import deque

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from src.WasatchAPI import WasatchAPI

# Rolling time span of the OPD-versus-time plot, in seconds.
TIME_WINDOW_S = 5.0

# Nanometers per micrometer, used to display OPD axes in µm.
NM_PER_UM = 1e3

# Target refresh period of the acquisition loop, in milliseconds.
REFRESH_MS = 30

# Initial upper bound of the displayed OPD range, in micrometers.
DEFAULT_OPD_VIEW_UM = 600


class AcquisitionWorker(QtCore.QObject):
    """Acquires frames and computes their OPD spectrum off the GUI thread.

    Runs a self-rescheduling loop: each iteration snaps one frame, transforms
    it with :meth:`WasatchAPI.zoom_fft`, locates the dominant OPD and emits
    everything as a single signal.

    Attributes:
        frameReady: Emitted per frame with
            ``(raw_signal, spectrum, peak_opd_nm, timestamp_s)``.
        errorRaised: Emitted with a message when acquisition fails.

    """

    frameReady = QtCore.Signal(object, object, float, float)
    errorRaised = QtCore.Signal(str)

    def __init__(self, api: WasatchAPI):
        """Store the API handle and prepare the worker in a stopped state.

        Args:
            api: Spectrometer API used to acquire and transform frames.

        """
        super().__init__()
        self.api = api
        self._running = False
        self._timer: QtCore.QTimer | None = None

    @QtCore.Slot()
    def start(self) -> None:
        """Create the loop timer inside the worker thread and start it."""
        if self._running:
            return

        self._running = True
        self._timer = QtCore.QTimer()
        self._timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._acquire_once)
        self._timer.start(REFRESH_MS)

    @QtCore.Slot()
    def stop(self) -> None:
        """Stop the loop timer and mark the worker as idle."""
        self._running = False

        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    @QtCore.Slot()
    def _acquire_once(self) -> None:
        """Acquire, transform and publish a single frame."""
        if not self._running:
            return

        try:
            raw_signal = self.api.snap()
            spectrum = self.api.zoom_fft(raw_signal)
            peak_opd, _ = self.api.peak_opd(spectrum)
        except Exception as error:  # noqa: BLE001 - surfaced in the GUI
            self.stop()
            self.errorRaised.emit(str(error))
            return

        self.frameReady.emit(raw_signal, spectrum, peak_opd, time.perf_counter())


class MainWindow(QtWidgets.QMainWindow):
    """Main window holding the control panel and the three live plots."""

    def __init__(self, api: WasatchAPI):
        """Build the interface and wire it to the acquisition worker.

        Args:
            api: Spectrometer API instance to control and visualize.

        """
        super().__init__()
        self.api = api
        self._peak_times: deque[float] = deque()
        self._peak_values: deque[float] = deque()
        self._frame_count = 0
        self._fps_reference = time.perf_counter()

        self.setWindowTitle("High-Frequency OCT")
        self.resize(1180, 820)

        central = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.addWidget(self._build_controls(), 0)
        layout.addWidget(self._build_plots(), 1)
        self.setCentralWidget(central)

        self.statusBar().showMessage("Detenido")
        self._start_worker()

    def _build_controls(self) -> QtWidgets.QWidget:
        """Create the left-hand control panel.

        Returns:
            Panel widget with camera selection, sensor parameters and the
            acquisition start/stop button.

        """
        panel = QtWidgets.QWidget()
        panel.setFixedWidth(260)
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setSpacing(6)

        self.camera_box = QtWidgets.QComboBox()
        self.camera_box.addItems([str(name) for name in self.api.list_cameras()])
        connect_button = QtWidgets.QPushButton("Conectar cámara")
        connect_button.clicked.connect(self._connect_camera)

        layout.addWidget(QtWidgets.QLabel("Cámara"))
        layout.addWidget(self.camera_box)
        layout.addWidget(connect_button)
        layout.addSpacing(10)

        self.gain_spin = self._add_parameter(
            layout, "Ganancia", (0, 255), self.api.gain, "gain",
        )
        self.offset_spin = self._add_parameter(
            layout, "Offset", (0, 255), self.api.offset, "offset",
        )
        self.integration_spin = self._add_parameter(
            layout, "T. integración (µs)", (1, 32767),
            self.api.integration_time, "integration_time",
        )
        self.line_spin = self._add_parameter(
            layout, "T. línea (µs)", (22, 65535), self.api.line_time, "line_time",
        )

        layout.addSpacing(10)
        # The full OPD axis spans several millimeters, so a near-surface peak
        # would be squeezed against the left edge; this limits the displayed
        # depth without touching the transform itself.
        self.opd_range_spin = QtWidgets.QSpinBox()
        self.opd_range_spin.setRange(10, int(self.api.max_opd / NM_PER_UM))
        self.opd_range_spin.setValue(DEFAULT_OPD_VIEW_UM)
        self.opd_range_spin.setSingleStep(50)
        self.opd_range_spin.setKeyboardTracking(False)
        self.opd_range_spin.valueChanged.connect(self._apply_opd_range)
        layout.addWidget(QtWidgets.QLabel("OPD visible máx (µm)"))
        layout.addWidget(self.opd_range_spin)

        self.autoscale_check = QtWidgets.QCheckBox("Autoescala vertical")
        self.autoscale_check.setChecked(True)
        layout.addWidget(self.autoscale_check)

        layout.addSpacing(10)
        self.run_button = QtWidgets.QPushButton("Iniciar")
        self.run_button.setCheckable(True)
        self.run_button.toggled.connect(self._toggle_acquisition)
        layout.addWidget(self.run_button)

        layout.addSpacing(10)
        self.info_label = QtWidgets.QLabel()
        self.info_label.setWordWrap(True)
        self.info_label.setText(
            f"OPD mín: {self.api.min_opd / NM_PER_UM:.2f} µm\n"
            f"OPD máx: {self.api.max_opd / NM_PER_UM:.0f} µm\n"
            f"λ: {self.api.min_wavelength:.1f}–{self.api.max_wavelength:.1f} nm",
        )
        layout.addWidget(self.info_label)
        layout.addStretch(1)

        return panel

    def _add_parameter(self,
                       layout: QtWidgets.QVBoxLayout,
                       label: str,
                       limits: tuple[int, int],
                       value: int,
                       attribute: str) -> QtWidgets.QSpinBox:
        """Add a labelled spin box bound to an API property.

        Args:
            layout: Layout the widgets are appended to.
            label: Text shown above the spin box.
            limits: Tuple of (minimum, maximum) accepted values.
            value: Initial value.
            attribute: Name of the :class:`WasatchAPI` property to write.

        Returns:
            The created spin box.

        """
        minimum, maximum = limits
        spin = QtWidgets.QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        spin.setKeyboardTracking(False)
        spin.valueChanged.connect(
            lambda new_value: self._apply_parameter(attribute, new_value),
        )

        layout.addWidget(QtWidgets.QLabel(label))
        layout.addWidget(spin)

        return spin

    def _build_plots(self) -> QtWidgets.QWidget:
        """Create the three stacked live plots.

        Returns:
            Graphics layout widget containing the raw, Fourier and
            OPD-versus-time plots.

        """
        pg.setConfigOptions(antialias=True, background="k", foreground="w")
        graphics = pg.GraphicsLayoutWidget()

        raw_plot = graphics.addPlot(row=0, col=0, title="Señal cruda")
        raw_plot.setLabel("bottom", "Longitud de onda", units="nm")
        raw_plot.setLabel("left", "Irradiancia", units="cuentas")
        raw_plot.showGrid(x=True, y=True, alpha=0.2)
        self.raw_curve = raw_plot.plot(pen=pg.mkPen("#4fc3f7", width=1))
        self.raw_plot = raw_plot

        fft_plot = graphics.addPlot(row=1, col=0, title="Transformada (OPD)")
        fft_plot.setLabel("bottom", "Diferencia de camino óptico", units="µm")
        fft_plot.setLabel("left", "Amplitud")
        fft_plot.showGrid(x=True, y=True, alpha=0.2)
        self.fft_curve = fft_plot.plot(pen=pg.mkPen("#81c784", width=1))
        self.peak_marker = pg.InfiniteLine(
            angle=90,
            pen=pg.mkPen(
                "#ff8a65", width=1, style=QtCore.Qt.PenStyle.DashLine,
            ),
        )
        fft_plot.addItem(self.peak_marker)
        self.fft_plot = fft_plot

        peak_plot = graphics.addPlot(row=2, col=0, title="Pico OPD vs tiempo (5 s)")
        peak_plot.setLabel("bottom", "Tiempo", units="s")
        peak_plot.setLabel("left", "OPD del pico", units="µm")
        peak_plot.showGrid(x=True, y=True, alpha=0.2)
        peak_plot.setXRange(-TIME_WINDOW_S, 0.0)
        self.peak_curve = peak_plot.plot(pen=pg.mkPen("#ffd54f", width=1))
        self.peak_plot = peak_plot

        # Static x axes: they never change during acquisition.
        self._wavelength_axis = self.api.wavelength
        self._opd_axis_um = self.api.opd / NM_PER_UM
        fft_plot.setXRange(0.0, DEFAULT_OPD_VIEW_UM)

        return graphics

    @QtCore.Slot(int)
    def _apply_opd_range(self, maximum_um: int) -> None:
        """Limit the OPD axis of the Fourier plot to a shallower depth.

        Args:
            maximum_um: Upper bound of the displayed OPD range in micrometers.

        """
        self.fft_plot.setXRange(0.0, float(maximum_um))

    def _start_worker(self) -> None:
        """Move the acquisition worker into its own thread and connect it."""
        self.thread = QtCore.QThread()
        self.worker = AcquisitionWorker(self.api)
        self.worker.moveToThread(self.thread)
        self.worker.frameReady.connect(self._update_plots)
        self.worker.errorRaised.connect(self._report_error)
        self.thread.start()

    @QtCore.Slot(bool)
    def _toggle_acquisition(self, running: bool) -> None:
        """Start or stop the acquisition loop.

        Args:
            running: True when the button is pressed in (acquire), False to
                stop.

        """
        self.run_button.setText("Detener" if running else "Iniciar")

        if running:
            self._peak_times.clear()
            self._peak_values.clear()
            self._frame_count = 0
            self._fps_reference = time.perf_counter()
            QtCore.QMetaObject.invokeMethod(
                self.worker, "start", QtCore.Qt.ConnectionType.QueuedConnection,
            )
            self.statusBar().showMessage("Adquiriendo…")
        else:
            QtCore.QMetaObject.invokeMethod(
                self.worker, "stop", QtCore.Qt.ConnectionType.QueuedConnection,
            )
            self.statusBar().showMessage("Detenido")

    @QtCore.Slot(object, object, float, float)
    def _update_plots(self,
                      raw_signal: np.ndarray,
                      spectrum: np.ndarray,
                      peak_opd: float,
                      timestamp: float) -> None:
        """Redraw the three plots with a newly acquired frame.

        Args:
            raw_signal: Irradiance per pixel, shape ``(num_pixels,)``.
            spectrum: Absolute OPD spectrum aligned with the OPD axis.
            peak_opd: Dominant OPD in nanometers.
            timestamp: ``time.perf_counter()`` value of the acquisition.

        """
        self.raw_curve.setData(self._wavelength_axis, raw_signal)
        self.fft_curve.setData(self._opd_axis_um, spectrum)

        if self.autoscale_check.isChecked():
            self._autoscale_spectrum(spectrum)

        if np.isfinite(peak_opd):
            self.peak_marker.setPos(peak_opd / NM_PER_UM)
            self._peak_times.append(timestamp)
            self._peak_values.append(peak_opd / NM_PER_UM)

        # Drop samples that fell out of the rolling window.
        while self._peak_times and timestamp - self._peak_times[0] > TIME_WINDOW_S:
            self._peak_times.popleft()
            self._peak_values.popleft()

        if self._peak_times:
            relative_times = np.array(self._peak_times) - timestamp
            self.peak_curve.setData(relative_times, np.array(self._peak_values))

        self._update_status(peak_opd, timestamp)

    def _autoscale_spectrum(self, spectrum: np.ndarray) -> None:
        """Scale the Fourier plot to the peaks inside the visible OPD range.

        The DC/autocorrelation term below :attr:`WasatchAPI.min_opd` is orders
        of magnitude larger than the interference peaks, so it is excluded from
        the scaling to keep real reflectors visible.

        Args:
            spectrum: Absolute OPD spectrum aligned with the OPD axis.

        """
        visible = (self._opd_axis_um >= self.api.min_opd / NM_PER_UM) & (
            self._opd_axis_um <= self.opd_range_spin.value()
        )

        if not visible.any():
            return

        maximum = float(spectrum[visible].max())
        self.fft_plot.setYRange(0.0, maximum * 1.1 if maximum > 0 else 1.0)

    def _update_status(self, peak_opd: float, timestamp: float) -> None:
        """Refresh the status bar with the peak OPD and the frame rate.

        Args:
            peak_opd: Dominant OPD in nanometers.
            timestamp: ``time.perf_counter()`` value of the acquisition.

        """
        self._frame_count += 1
        elapsed = timestamp - self._fps_reference

        if elapsed < 1.0:
            return

        fps = self._frame_count / elapsed
        self._frame_count = 0
        self._fps_reference = timestamp
        self.statusBar().showMessage(
            f"Pico OPD: {peak_opd / NM_PER_UM:.2f} µm    |    {fps:.1f} fps",
        )

    def _apply_parameter(self, attribute: str, value: int) -> None:
        """Write a sensor parameter to the hardware.

        Args:
            attribute: Name of the :class:`WasatchAPI` property to set.
            value: New value.

        """
        try:
            setattr(self.api, attribute, value)
        except Exception as error:  # noqa: BLE001 - surfaced in the GUI
            self._report_error(str(error))

    def _connect_camera(self) -> None:
        """Open the camera selected in the combo box."""
        camera_id = self.camera_box.currentText()

        if not camera_id:
            self._report_error("No hay cámaras disponibles")
            return

        try:
            self.api.select_camera(camera_id)
        except Exception as error:  # noqa: BLE001 - surfaced in the GUI
            self._report_error(str(error))
            return

        self.gain_spin.setValue(self.api.gain)
        self.offset_spin.setValue(self.api.offset)
        self.integration_spin.setValue(self.api.integration_time)
        self.line_spin.setValue(self.api.line_time)
        self.statusBar().showMessage(f"Conectado a {camera_id}")

    @QtCore.Slot(str)
    def _report_error(self, message: str) -> None:
        """Show an error in the status bar and release the run button.

        Args:
            message: Text to display.

        """
        self.run_button.setChecked(False)
        self.statusBar().showMessage(f"Error: {message}")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        """Stop acquisition and join the worker thread before closing.

        Args:
            event: Qt close event.

        """
        self.worker.stop()
        self.thread.quit()
        self.thread.wait(2000)
        super().closeEvent(event)


def run(api: WasatchAPI | None = None) -> int:
    """Launch the user interface.

    Args:
        api: Spectrometer API to drive. Defaults to a fresh
            :class:`WasatchAPI`, which returns zero-filled frames until a
            camera is connected.

    Returns:
        Qt application exit code.

    """
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = MainWindow(api if api is not None else WasatchAPI())
    window.show()

    return application.exec()

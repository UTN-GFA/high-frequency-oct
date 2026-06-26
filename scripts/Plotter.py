"""Live plotting window for OCT spectrometer data."""

import pyqtgraph as pg
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget

from .Spectrometer import Spectrometer


def plot_live(spectrometer: Spectrometer) -> None:
    """Open a blocking window with live frame and OPD plots.

    Displays two real-time plots updating at 24 fps:
    - Frame (irradiance) vs wavelength in nm
    - OPD spectrum vs OPD in nm

    Args:
        spectrometer: Spectrometer instance to acquire frames from.

    """
    app = QApplication.instance() or QApplication()

    pg.setConfigOptions(antialias=True)

    window = QMainWindow()
    window.setWindowTitle("OCT Live Plot")
    window.resize(800, 600)

    central = QWidget()
    layout = QVBoxLayout(central)

    wavelength_plot = pg.PlotWidget(title="Frame (Wavelength Domain)")
    wavelength_plot.setLabel("bottom", "Wavelength", units="nm")
    wavelength_plot.setLabel("left", "Irradiance")

    opd_plot = pg.PlotWidget(title="Spectrum (OPD Domain)")
    opd_plot.setLabel("bottom", "OPD", units="nm")
    opd_plot.setLabel("left", "Spectrum")

    layout.addWidget(wavelength_plot)
    layout.addWidget(opd_plot)
    window.setCentralWidget(central)

    wavelength_nm = spectrometer.wavelength * 1e9

    frame_curve = wavelength_plot.plot(pen="y")
    spectrum_curve = opd_plot.plot(pen="c")

    def update():
        frame = spectrometer.snap()
        opds, spectrum = spectrometer.zoom_fft(frame)
        frame_curve.setData(wavelength_nm, frame)
        spectrum_curve.setData(opds * 1e9, spectrum)

    timer = QTimer()
    timer.timeout.connect(update)
    timer.start(42)

    window.show()
    app.exec()

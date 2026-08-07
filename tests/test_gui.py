"""Verify the real-time interface headless, driven by the simulator.

Runs the window under the ``offscreen`` Qt platform for a few seconds and
inspects what the three curves actually received, so the acquisition worker,
the signal plumbing and the plot wiring are all covered without a display or a
spectrometer.
"""

import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

from src.gui import NM_PER_UM, TIME_WINDOW_S, MainWindow
from src.simulator import SimulatedWasatchAPI

# Seconds of simulated acquisition per session; must exceed TIME_WINDOW_S so
# the rolling window is proven to discard old samples.
RUN_SECONDS = 6.0


@pytest.fixture(scope="module")
def session() -> dict:
    """Run the interface once and expose the resulting curve data.

    Returns:
        Mapping with the simulator, the window and the three curve datasets.

    """
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    api = SimulatedWasatchAPI()
    window = MainWindow(api)
    window.show()
    window.run_button.setChecked(True)

    QtCore.QTimer.singleShot(int(RUN_SECONDS * 1000), application.quit)
    application.exec()

    data = {
        "api": api,
        "window": window,
        "raw": window.raw_curve.getData(),
        "fft": window.fft_curve.getData(),
        "peak": window.peak_curve.getData(),
    }

    yield data

    window.close()


def test_raw_plot_spans_calibrated_wavelengths(session: dict) -> None:
    """Plot 1 shows one point per pixel over the calibrated wavelength axis."""
    api, (raw_x, raw_y) = session["api"], session["raw"]

    assert len(raw_x) == api.num_pixels
    assert raw_x[0] == pytest.approx(api.min_wavelength)
    assert raw_x[-1] == pytest.approx(api.max_wavelength)
    assert np.ptp(raw_y) > 0.0


def test_fft_plot_spans_opd_axis(session: dict) -> None:
    """Plot 2 shows the spectrum over the analysed band."""
    api, (fft_x, fft_y) = session["api"], session["fft"]

    assert len(fft_x) == api.length_opd
    assert fft_x[0] == pytest.approx(api.min_opd / NM_PER_UM)
    assert fft_x[-1] == pytest.approx(api.opd[-1] / NM_PER_UM)
    assert np.all(fft_y >= 0.0)


def test_peak_trace_respects_rolling_window(session: dict) -> None:
    """Plot 3 keeps only the most recent ``TIME_WINDOW_S`` seconds."""
    peak_x, _ = session["peak"]

    assert len(peak_x) > 10
    assert peak_x.min() >= -TIME_WINDOW_S - 0.1
    assert peak_x.max() <= 0.0 + 1e-9


def test_peak_trace_follows_simulated_modulation(session: dict) -> None:
    """The tracked peak reproduces the oscillating sample mirror."""
    api, (_, peak_y) = session["api"], session["peak"]

    low = (api.mean_opd - api.modulation_amplitude) / NM_PER_UM
    high = (api.mean_opd + api.modulation_amplitude) / NM_PER_UM

    assert np.all(peak_y > low - 5.0)
    assert np.all(peak_y < high + 5.0)
    assert np.ptp(peak_y) > 10.0, "el pico no se mueve; la modulación se perdió"


def test_opd_band_controls_drive_the_api(session: dict) -> None:
    """The band spin boxes write through to the API and rescale the plot."""
    api, window = session["api"], session["window"]

    window.min_opd_spin.setValue(200.0)
    window.max_opd_spin.setValue(400.0)

    assert api.min_opd == pytest.approx(200e3)
    assert api.max_opd == pytest.approx(400e3)
    assert window.fft_plot.viewRange()[0][0] == pytest.approx(200.0, abs=20.0)
    assert window._opd_axis_um[0] == pytest.approx(200.0)


def test_narrow_band_sharpens_gui_axis(session: dict) -> None:
    """Narrowing the band through the UI densifies the plotted OPD axis."""
    window = session["window"]

    window._reset_opd_band()
    wide_step = window._opd_axis_um[1] - window._opd_axis_um[0]

    window.min_opd_spin.setValue(200.0)
    window.max_opd_spin.setValue(400.0)
    narrow_step = window._opd_axis_um[1] - window._opd_axis_um[0]

    assert narrow_step < wide_step / 10.0


def test_band_reset_button_restores_full_range(session: dict) -> None:
    """The reset control clears the user band on the API."""
    api, window = session["api"], session["window"]

    window.min_opd_spin.setValue(200.0)
    window.max_opd_spin.setValue(400.0)
    window._reset_opd_band()

    assert api.min_opd == pytest.approx(2.0 * api.axial_resolution)
    assert api.max_opd == pytest.approx(api.full_max_opd)


def test_band_change_clears_stale_peak_history(session: dict) -> None:
    """Peaks measured under a previous band are discarded."""
    window = session["window"]

    window._peak_times.append(1.0)
    window._peak_values.append(300.0)
    window._reset_opd_band()

    assert len(window._peak_times) == 0


def test_autoscale_uses_analysed_band(session: dict) -> None:
    """Autoscaling fits the spectrum, which no longer contains the DC term."""
    api, window = session["api"], session["window"]
    window._reset_opd_band()
    spectrum = api.zoom_fft(api.snap())

    window.autoscale_check.setChecked(True)
    window._autoscale_spectrum(spectrum)
    y_top = window.fft_plot.viewRange()[1][1]

    assert y_top == pytest.approx(float(spectrum.max()) * 1.1, rel=0.3)


def test_worker_thread_stops_on_close() -> None:
    """Closing the window joins the acquisition thread."""
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = MainWindow(SimulatedWasatchAPI())
    window.show()
    window.run_button.setChecked(True)
    window.close()

    assert not window.thread.isRunning()

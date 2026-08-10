"""Verify the real-time interface headless, driven by the simulator.

Runs the window under the ``offscreen`` Qt platform for a few seconds and
inspects what the three curves actually received, so the acquisition worker,
the signal plumbing and the plot wiring are all covered without a display or a
spectrometer.
"""

import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

from src.gui import NM_PER_UM, REFRESH_MS, TIME_WINDOW_S, MainWindow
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


def test_peak_trace_has_one_point_per_line(session: dict) -> None:
    """Plot 3 accumulates every line, not one point per frame.

    Frames arrive at most every ``REFRESH_MS``, so a frame-per-point trace
    could not hold more than a few hundred samples over the window; one point
    per line puts it an order of magnitude higher.
    """
    api, (peak_x, _) = session["api"], session["peak"]
    max_frames = TIME_WINDOW_S / (REFRESH_MS / 1000.0)

    assert len(peak_x) > max_frames * 2, (
        f"{len(peak_x)} puntos: parece uno por frame, no uno por línea"
    )
    assert api.nlines > 1


def test_peak_trace_spacing_matches_line_time(session: dict) -> None:
    """Consecutive samples within a frame are one line time apart."""
    api, (peak_x, _) = session["api"], session["peak"]
    line_period_s = api.line_time * 1e-6

    # Gaps between frames are larger, so the within-frame spacing is the mode.
    spacings = np.diff(np.sort(peak_x))
    within_frame = spacings[spacings < line_period_s * 10]

    assert len(within_frame) > 0
    assert np.median(within_frame) == pytest.approx(line_period_s, rel=0.01)


def test_peak_trace_resolves_intra_frame_motion(session: dict) -> None:
    """Lines inside one frame differ, proving sub-frame motion is captured.

    The mirror only moves ~1.3 µm during a frame, which is below the ~4.2 µm
    bin of the full band, so every line would quantize to the same bin. The
    band is narrowed first, which is exactly the case where per-line tracking
    buys resolution over per-frame tracking.
    """
    api = session["api"]
    api.min_opd, api.max_opd = 200e3, 400e3

    try:
        peaks = api.peak_opds(api.zoom_fft(api.snap()))

        assert len(peaks) == api.nlines
        assert np.ptp(peaks) > 0.0, "todas las líneas del frame dan el mismo pico"
        assert len(np.unique(peaks)) > 2
    finally:
        api.min_opd, api.max_opd = None, None


def test_status_bar_reports_line_rate(session: dict) -> None:
    """The status bar surfaces the line rate, not just the frame rate."""
    assert "líneas/s" in session["window"].statusBar().currentMessage()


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

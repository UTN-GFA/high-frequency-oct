"""Headless smoke test of the real-time user interface.

Drives :mod:`src.gui` with the simulator under the ``offscreen`` Qt platform,
so the acquisition worker, the Qt signal plumbing and the three plots are all
exercised without a display or a spectrometer.
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

from src.gui import NM_PER_UM, TIME_WINDOW_S, MainWindow  # noqa: E402
from src.simulator import SimulatedWasatchAPI  # noqa: E402

RUN_SECONDS = 6.0

# Minimum number of OPD samples expected in the rolling window.
MIN_TRACE_POINTS = 10

# Minimum peak-to-peak excursion expected from the simulated mirror, in µm.
MIN_EXCURSION_UM = 10.0

# Tolerance around the simulated OPD range, in µm.
RANGE_TOLERANCE_UM = 5.0



def main() -> int:
    """Run the interface for a few seconds and assert the plots got data.

    Returns:
        Process exit code: 0 on success, 1 if a check failed.

    """
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    api = SimulatedWasatchAPI()
    window = MainWindow(api)
    window.show()
    window.run_button.setChecked(True)

    QtCore.QTimer.singleShot(int(RUN_SECONDS * 1000), application.quit)
    application.exec()

    raw_x, raw_y = window.raw_curve.getData()
    fft_x, fft_y = window.fft_curve.getData()
    peak_x, peak_y = window.peak_curve.getData()

    print(f"frames en ventana temporal : {len(window._peak_times)}")
    print(f"señal cruda                : {len(raw_x)} puntos, "
          f"λ {raw_x.min():.1f}–{raw_x.max():.1f} nm, "
          f"I {raw_y.min():.0f}–{raw_y.max():.0f}")
    print(f"espectro OPD               : {len(fft_x)} puntos, "
          f"0–{fft_x.max():.0f} µm")
    print(f"pico OPD vs t              : {len(peak_x)} puntos, "
          f"t {peak_x.min():.2f}–{peak_x.max():.2f} s, "
          f"OPD {peak_y.min():.1f}–{peak_y.max():.1f} µm")

    expected_min = (api.mean_opd - api.modulation_amplitude) / NM_PER_UM
    expected_max = (api.mean_opd + api.modulation_amplitude) / NM_PER_UM
    print(f"OPD esperado               : {expected_min:.1f}–{expected_max:.1f} µm")

    checks = {
        "señal cruda dibujada": len(raw_x) == api.num_pixels,
        "espectro dibujado": len(fft_x) == api.length_opd,
        "traza temporal poblada": len(peak_x) > MIN_TRACE_POINTS,
        "ventana de 5 s respetada": peak_x.min() >= -TIME_WINDOW_S - 0.1,
        "pico dentro del rango simulado": bool(
            np.all(peak_y > expected_min - RANGE_TOLERANCE_UM)
            and np.all(peak_y < expected_max + RANGE_TOLERANCE_UM),
        ),
        "el pico se mueve (modulación)": float(
            peak_y.max() - peak_y.min(),
        ) > MIN_EXCURSION_UM,
    }

    print()
    for name, passed in checks.items():
        print(f"[{'OK ' if passed else 'FAIL'}] {name}")

    window.close()

    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

"""Verify the Fourier chain against synthetic interferograms of known OPD.

Feeds ``I(k) = S(k)·[1 + V·cos(OPD·k)]`` into :meth:`WasatchAPI.zoom_fft` for
several optical path differences and checks that the recovered peak matches the
input to within the axial resolution ``OPD_min = 2π/Δk`` (teoría).
"""

import sys

import numpy as np

from src.WasatchAPI import WasatchAPI

# Optical path differences to probe, in nanometers.
TEST_OPDS = (50e3, 200e3, 500e3, 1e6, 2e6)

NM_PER_UM = 1e3


def build_interferogram(api: WasatchAPI, opd: float) -> np.ndarray:
    """Synthesize a pixel-ordered interferogram for a single reflector.

    Args:
        api: API providing the wavelength calibration.
        opd: Optical path difference of the reflector in nanometers.

    Returns:
        Irradiance per pixel, shape ``(num_pixels,)``.

    """
    wavenumber = 2 * np.pi / api.wavelength
    center = wavenumber.mean()
    bandwidth = 0.3 * (wavenumber.max() - wavenumber.min())
    envelope = np.exp(-(((wavenumber - center) / bandwidth) ** 2))

    return envelope * (1.0 + 0.8 * np.cos(opd * wavenumber))


def main() -> int:
    """Run the OPD recovery checks.

    Returns:
        Process exit code: 0 if every OPD is recovered within tolerance.

    """
    api = WasatchAPI()
    tolerance = api.min_opd  # axial resolution, 2π/Δk
    print(f"resolución axial (OPD_min) : {tolerance / NM_PER_UM:.2f} µm")
    print(f"profundidad máx (OPD_max)  : {api.max_opd / NM_PER_UM:.0f} µm\n")

    failures = 0
    for opd in TEST_OPDS:
        spectrum = api.zoom_fft(build_interferogram(api, opd))
        measured, _ = api.peak_opd(spectrum)
        error = abs(measured - opd)
        passed = error <= tolerance
        failures += not passed

        print(f"[{'OK ' if passed else 'FAIL'}] OPD in {opd / NM_PER_UM:8.1f} µm "
              f"-> medido {measured / NM_PER_UM:8.1f} µm "
              f"(error {error / NM_PER_UM:5.2f} µm)")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

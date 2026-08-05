"""Verify the Fourier-domain processing chain against known reflectors.

Feeds ``I(k) = S(k)·[1 + V·cos(OPD·k)]`` into :meth:`WasatchAPI.zoom_fft` and
checks that the recovered peak matches the input to within the axial
resolution ``OPD_min = 2π/Δk`` (teoría, "Dominio de Fourier").
"""

import numpy as np
import pytest

from src.WasatchAPI import WasatchAPI
from tests.conftest import NM_PER_UM

# Optical path differences to probe, in nanometers.
TEST_OPDS = (50e3, 200e3, 500e3, 1e6, 2e6)


@pytest.mark.parametrize("opd", TEST_OPDS)
def test_recovers_known_opd(api: WasatchAPI, interferogram, opd: float) -> None:
    """The recovered peak matches the simulated reflector."""
    measured, _ = api.peak_opd(api.zoom_fft(interferogram(api, opd)))

    assert abs(measured - opd) <= api.min_opd, (
        f"OPD {opd / NM_PER_UM:.1f} µm -> {measured / NM_PER_UM:.1f} µm"
    )


def test_wavenumber_pairing_not_reversed(api: WasatchAPI, interferogram) -> None:
    """Guard the k/signal pairing fix.

    ``wavenumber`` is flipped to be increasing, so the irradiance must be
    flipped with it. Pairing an unflipped signal collapsed a 1 mm reflector to
    roughly 12 µm, so a grossly low reading means the flip was lost again.
    """
    measured, _ = api.peak_opd(api.zoom_fft(interferogram(api, 1e6)))

    assert measured > 9e5, f"emparejamiento invertido: {measured / NM_PER_UM:.1f} µm"


def test_spectrum_aligns_with_opd_axis(api: WasatchAPI, interferogram) -> None:
    """The spectrum has one sample per OPD bin."""
    spectrum = api.zoom_fft(interferogram(api, 2e5))

    assert spectrum.shape == api.opd.shape
    assert np.all(spectrum >= 0.0)


def test_peak_opd_ignores_dc_term(api: WasatchAPI) -> None:
    """The DC/autocorrelation term below ``min_opd`` is not reported."""
    spectrum = np.zeros(api.length_opd)
    spectrum[0] = 1e9
    spectrum[api.opd.searchsorted(3e5)] = 1.0

    measured, amplitude = api.peak_opd(spectrum)

    assert abs(measured - 3e5) <= api.min_opd
    assert amplitude == pytest.approx(1.0)


def test_peak_opd_without_valid_bins(api: WasatchAPI) -> None:
    """A degenerate OPD axis yields NaN instead of raising."""
    api.length_opd = 1

    assert np.isnan(api.peak_opd(np.zeros(1))[0])

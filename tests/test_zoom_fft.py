"""Verify the Fourier-domain processing chain against known reflectors.

Feeds ``I(k) = S(k)·[1 + V·cos(OPD·k)]`` into :meth:`WasatchAPI.zoom_fft` and
checks that the recovered peak matches the input to within the axial
resolution ``OPD_min = 2π/Δk`` (teoría, "Dominio de Fourier").
"""

import numpy as np
import pytest

from src.WasatchAPI import WasatchAPI

# Nanometers per micrometer, for readable assertions.
NM_PER_UM = 1e3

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
    """The default band starts above the DC/autocorrelation lobe."""
    assert api.min_opd > api.axial_resolution
    assert api.opd[0] == pytest.approx(api.min_opd)


def test_peak_opd_on_empty_spectrum(api: WasatchAPI) -> None:
    """An empty spectrum yields NaN instead of raising."""
    assert np.isnan(api.peak_opd(np.array([]))[0])


def test_band_defaults_to_full_depth(api: WasatchAPI) -> None:
    """Unset bounds span from the DC-rejection floor to the imaging depth."""
    assert api.min_opd == pytest.approx(2.0 * api.axial_resolution)
    assert api.max_opd == pytest.approx(api.full_max_opd)


def test_user_band_is_honoured(api: WasatchAPI) -> None:
    """Setting the bounds restricts the OPD axis to exactly that band."""
    api.min_opd = 200e3
    api.max_opd = 400e3

    assert api.opd[0] == pytest.approx(200e3)
    assert api.opd[-1] < 400e3
    assert len(api.opd) == api.length_opd


def test_band_reset_restores_defaults(api: WasatchAPI) -> None:
    """Assigning None falls back to the theoretical bounds."""
    api.min_opd, api.max_opd = 200e3, 400e3
    api.min_opd, api.max_opd = None, None

    assert api.min_opd == pytest.approx(2.0 * api.axial_resolution)
    assert api.max_opd == pytest.approx(api.full_max_opd)


@pytest.mark.parametrize("opd", (250e3, 300e3, 350e3))
def test_narrow_band_improves_accuracy(api: WasatchAPI, interferogram,
                                       opd: float) -> None:
    """A narrow band resolves the reflector far better than the full band."""
    wide_error = abs(api.peak_opd(api.zoom_fft(interferogram(api, opd)))[0] - opd)

    api.min_opd, api.max_opd = 200e3, 400e3
    narrow_error = abs(api.peak_opd(api.zoom_fft(interferogram(api, opd)))[0] - opd)

    assert narrow_error < wide_error
    assert narrow_error <= float(api.opd[1] - api.opd[0])


def test_narrow_band_increases_sampling_density(api: WasatchAPI) -> None:
    """Narrowing the band concentrates the same bins on a smaller span."""
    wide_step = float(api.opd[1] - api.opd[0])

    api.min_opd, api.max_opd = 200e3, 400e3
    narrow_step = float(api.opd[1] - api.opd[0])

    assert narrow_step < wide_step / 10.0


def test_zoom_fft_transforms_a_whole_frame(api: WasatchAPI, interferogram) -> None:
    """A 2-D frame yields one spectrum per line, matching line-by-line work."""
    opds = (250e3, 300e3, 350e3)
    frame = np.vstack([interferogram(api, opd) for opd in opds])

    spectra = api.zoom_fft(frame)

    assert spectra.shape == (len(opds), api.length_opd)
    for index, opd in enumerate(opds):
        single = api.zoom_fft(frame[index])
        assert np.allclose(spectra[index], single)
        assert abs(api.peak_opd(spectra[index])[0] - opd) <= api.min_opd


def test_frame_flip_does_not_reorder_lines(api: WasatchAPI,
                                           interferogram) -> None:
    """Guard the ``axis=-1`` flip.

    ``zoom_fft`` flips the pixel axis to pair each sample with its wavenumber.
    A bare ``np.flip`` also reverses the line order of a 2-D frame, silently
    swapping which line each peak belongs to, so the peaks are checked against
    the order the lines were built in.
    """
    opds = (250e3, 350e3)
    frame = np.vstack([interferogram(api, opd) for opd in opds])

    peaks = api.peak_opds(api.zoom_fft(frame))

    assert peaks[0] < peaks[1], "el orden de las líneas se invirtió"


def test_peak_opds_matches_scalar_peak_opd(api: WasatchAPI,
                                           interferogram) -> None:
    """The vectorized peak finder agrees with the scalar one, line by line."""
    frame = np.vstack([interferogram(api, opd) for opd in (250e3, 300e3)])
    spectra = api.zoom_fft(frame)

    assert np.array_equal(
        api.peak_opds(spectra),
        [api.peak_opd(spectrum)[0] for spectrum in spectra],
    )


def test_line_timestamps_are_spaced_by_line_time(api: WasatchAPI) -> None:
    """Line times are equally spaced and end at the frame timestamp."""
    frame_end = 10.0
    times = api.line_timestamps(100, frame_end)

    assert times[-1] == pytest.approx(frame_end)
    assert len(times) == 100
    assert np.allclose(np.diff(times), api.line_time * 1e-6)

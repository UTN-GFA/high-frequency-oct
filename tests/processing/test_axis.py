"""Tests of SpectralAxis: derived values with the real calibration and E1."""

import numpy as np
import pytest

from hfoct.processing import ProcessingInputError, SpectralAxis


def test_values_with_current_calibration(wavelength_nm: np.ndarray) -> None:
    """Derived values match the SDS table for the current calibration."""
    axis = SpectralAxis.from_wavelength(wavelength_nm)
    assert axis.n_k == axis.n_pixels == 2048
    assert axis.wavelength_nm[0] == pytest.approx(794.223)
    assert axis.wavelength_nm[-1] == pytest.approx(877.973, abs=1e-3)
    assert axis.k_uniform_rad_per_nm[0] == pytest.approx(7.156469e-3, rel=1e-6)
    assert axis.k_uniform_rad_per_nm[-1] == pytest.approx(7.911110e-3, rel=1e-6)
    assert axis.dk_rad_per_nm == pytest.approx(3.6866e-7, rel=1e-4)
    assert axis.center_wavelength_nm == pytest.approx(834.0, abs=0.05)
    assert axis.max_opd_limit_nm == pytest.approx(6.8131e6, rel=1e-4)
    assert axis.max_depth_nm == pytest.approx(axis.max_opd_limit_nm / 2)
    assert axis.natural_bin_nm == pytest.approx(8322, abs=1)
    assert axis.detector_resolution_nm == pytest.approx(10_047, abs=1)


def test_k_axes(wavelength_nm: np.ndarray) -> None:
    """Pixel k decreases, the uniform grid spans the same ends with step δk."""
    axis = SpectralAxis.from_wavelength(wavelength_nm)
    assert (np.diff(axis.k_pixel_rad_per_nm) < 0).all()
    steps = np.diff(axis.k_uniform_rad_per_nm)
    np.testing.assert_allclose(steps, axis.dk_rad_per_nm, rtol=1e-9)
    assert axis.k_uniform_rad_per_nm[0] == axis.k_pixel_rad_per_nm[-1]
    assert axis.k_uniform_rad_per_nm[-1] == axis.k_pixel_rad_per_nm[0]
    # The coarsest pixel step is at the blue end (pixel 0), as A3 says.
    pixel_steps = -np.diff(axis.k_pixel_rad_per_nm)
    assert np.argmax(pixel_steps) == 0
    assert pixel_steps[0] == pytest.approx(4.61e-7, rel=1e-2)
    assert pixel_steps[-1] == pytest.approx(2.89e-7, rel=1e-2)


def test_arrays_are_read_only_copies(wavelength_nm: np.ndarray) -> None:
    """The axis copies the wavelength and its arrays are read-only."""
    source = wavelength_nm.copy()
    axis = SpectralAxis.from_wavelength(source)
    source[0] = 1.0
    assert axis.wavelength_nm[0] == pytest.approx(794.223)
    for array in (
        axis.wavelength_nm,
        axis.k_pixel_rad_per_nm,
        axis.k_uniform_rad_per_nm,
    ):
        with pytest.raises(ValueError, match="read-only"):
            array[0] = 0.0


def test_accepts_lists_and_integers() -> None:
    """Any real array-like is accepted and stored as float64."""
    axis = SpectralAxis.from_wavelength([800, 801, 803])
    assert axis.n_pixels == 3
    assert axis.wavelength_nm.dtype == np.float64


@pytest.mark.parametrize(
    "wavelength",
    [
        pytest.param([[800.0, 801.0]], id="2-D"),
        pytest.param([800.0], id="one-element"),
        pytest.param([], id="empty"),
        pytest.param([800.0, np.nan, 802.0], id="nan"),
        pytest.param([800.0, np.inf], id="inf"),
        pytest.param([-1.0, 800.0], id="negative"),
        pytest.param([0.0, 800.0], id="zero"),
        pytest.param([800.0, 800.0, 801.0], id="repeated"),
        pytest.param([802.0, 801.0], id="decreasing"),
        pytest.param([800.0 + 1j, 801.0], id="complex"),
        pytest.param(["a", "b"], id="text"),
        pytest.param([True, False], id="bool"),
    ],
)
def test_invalid_wavelength_raises_e1(wavelength: object) -> None:
    """E1: unusable wavelength axes raise ProcessingInputError."""
    with pytest.raises(ProcessingInputError):
        SpectralAxis.from_wavelength(wavelength)

"""Fixtures of the processing tests: the real λ axis with the current calibration."""

import numpy as np
import pytest

from hfoct.processing import Processor
from tests.processing.synthetic import calibration_wavelength_nm


@pytest.fixture(scope="session")
def wavelength_nm() -> np.ndarray:
    """Real, non-uniform λ axis of 2048 pixels, read-only."""
    wavelength = calibration_wavelength_nm()
    wavelength.flags.writeable = False
    return wavelength


@pytest.fixture(scope="session")
def k_pixel(wavelength_nm: np.ndarray) -> np.ndarray:
    """``2π/λ`` of each pixel, in rad/nm."""
    return 2 * np.pi / wavelength_nm


@pytest.fixture(scope="session")
def default_processor(wavelength_nm: np.ndarray) -> Processor:
    """Processor with the default configuration."""
    return Processor(wavelength_nm)

"""Shared fixtures for the test suite.

Qt must be told to use the windowless platform plugin before any Qt module is
imported, so the environment variable is set at collection time.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from src.WasatchAPI import WasatchAPI  # noqa: E402

# Nanometers per micrometer, for readable assertions.
NM_PER_UM = 1e3


@pytest.fixture
def api() -> WasatchAPI:
    """Return a hardware-free API instance carrying the real calibration."""
    return WasatchAPI()


@pytest.fixture
def interferogram():
    """Return a factory building interferograms of a known OPD.

    Returns:
        Callable taking ``(api, opd)`` and returning the pixel-ordered
        irradiance of a single reflector under a Gaussian source envelope.

    """
    def build(api: WasatchAPI, opd: float) -> np.ndarray:
        k = 2 * np.pi / api.wavelength
        envelope = np.exp(-(((k - k.mean()) / (0.3 * (k.max() - k.min()))) ** 2))

        return envelope * (1.0 + 0.8 * np.cos(opd * k))

    return build

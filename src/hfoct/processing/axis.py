"""Wavenumber axis derived from the wavelength calibration (A1, A3, A4)."""

from dataclasses import dataclass
from typing import Self

import numpy as np
from numpy.typing import ArrayLike

from hfoct.processing.errors import ProcessingInputError

# Root of sin(x)/x = 1/2. The PSF of a flat spectrum is |sinc(OPD·Δk/2)|, so
# its FWHM in OPD is 4·x/Δk = 7.582/Δk (A4).
SINC_HALF_MAX_X = 1.8954942670339809
DETECTOR_FWHM_FACTOR = 4.0 * SINC_HALF_MAX_X
_MIN_PIXELS = 2


def _readonly(array: np.ndarray) -> np.ndarray:
    array.flags.writeable = False
    return array


def check_real_array(value: ArrayLike, name: str) -> np.ndarray:
    """Convert to an array and reject complex, boolean and non-numeric dtypes.

    Args:
        value: Anything ``numpy.asarray`` accepts.
        name: Name used in the error message.

    Returns:
        The array, without copying when possible.

    Raises:
        ProcessingInputError: If the dtype is not a real integer or float.

    """
    try:
        array = np.asarray(value)
    except (TypeError, ValueError) as error:
        msg = f"{name} no es un arreglo numérico: {error}"
        raise ProcessingInputError(msg) from error
    if not (
        np.issubdtype(array.dtype, np.integer)
        or np.issubdtype(array.dtype, np.floating)
    ):
        msg = f"{name} debe ser un arreglo real (entero o flotante), no {array.dtype}"
        raise ProcessingInputError(msg)
    return array


@dataclass(frozen=True, eq=False)
class SpectralAxis:
    """Wavenumber axis of a spectrometer, derived only from ``wavelength_nm``.

    Build it with :meth:`from_wavelength`. All arrays are read-only.

    Attributes:
        wavelength_nm: Wavelength of each pixel, ``(n_pixels,)``, increasing.
        k_pixel_rad_per_nm: ``2π/λ`` of each pixel, decreasing with the index.
        k_uniform_rad_per_nm: Uniform grid ``k_min + j·δk``, ``(n_k,)``,
            increasing, where the lines are resampled (A1).
        n_k: Points of the uniform grid, equal to ``n_pixels``.
        dk_rad_per_nm: Step ``δk`` of the uniform grid.
        center_wavelength_nm: ``2π / k_mid``, with ``k_mid`` the middle of the
            k range.
        max_opd_limit_nm: Largest OPD without aliasing in any pixel,
            ``π / max(δk_pixel)`` (A3).
        max_depth_nm: ``max_opd_limit_nm / 2``, the depth in reflection.
        natural_bin_nm: ``2π / (n_k·δk)``, the OPD bin of a plain DFT.
        detector_resolution_nm: FWHM of the PSF of a flat spectrum filling the
            detector, ``7.582 / Δk`` (A4).

    """

    wavelength_nm: np.ndarray
    k_pixel_rad_per_nm: np.ndarray
    k_uniform_rad_per_nm: np.ndarray
    n_k: int
    dk_rad_per_nm: float
    center_wavelength_nm: float
    max_opd_limit_nm: float
    max_depth_nm: float
    natural_bin_nm: float
    detector_resolution_nm: float

    @classmethod
    def from_wavelength(cls, wavelength_nm: ArrayLike) -> Self:
        """Build the axis from the calibrated wavelength of each pixel.

        Args:
            wavelength_nm: Wavelength of each pixel in nm, 1-D, finite,
                positive and strictly increasing.

        Returns:
            The axis, with every derived value computed.

        Raises:
            ProcessingInputError: If ``wavelength_nm`` breaks any of those
                conditions (E1).

        """
        wavelength = check_real_array(wavelength_nm, "wavelength_nm")
        if wavelength.ndim != 1 or wavelength.size < _MIN_PIXELS:
            msg = (
                "wavelength_nm debe ser 1-D con al menos 2 elementos, "
                f"se recibió la forma {wavelength.shape}"
            )
            raise ProcessingInputError(msg)
        wavelength = np.array(wavelength, dtype=np.float64)
        if not np.isfinite(wavelength).all() or (wavelength <= 0).any():
            msg = "wavelength_nm debe tener valores finitos y positivos"
            raise ProcessingInputError(msg)
        if not (np.diff(wavelength) > 0).all():
            msg = "wavelength_nm debe ser estrictamente creciente"
            raise ProcessingInputError(msg)

        n_k = wavelength.size
        k_pixel = 2.0 * np.pi / wavelength
        k_min = float(k_pixel[-1])
        k_max = float(k_pixel[0])
        k_span = k_max - k_min
        dk = k_span / (n_k - 1)
        k_uniform = np.linspace(k_min, k_max, n_k)
        max_pixel_step = float(np.max(-np.diff(k_pixel)))
        max_opd_limit = np.pi / max_pixel_step
        return cls(
            wavelength_nm=_readonly(wavelength),
            k_pixel_rad_per_nm=_readonly(k_pixel),
            k_uniform_rad_per_nm=_readonly(k_uniform),
            n_k=n_k,
            dk_rad_per_nm=dk,
            center_wavelength_nm=2.0 * np.pi / ((k_min + k_max) / 2.0),
            max_opd_limit_nm=max_opd_limit,
            max_depth_nm=max_opd_limit / 2.0,
            natural_bin_nm=2.0 * np.pi / (n_k * dk),
            detector_resolution_nm=DETECTOR_FWHM_FACTOR / k_span,
        )

    @property
    def n_pixels(self) -> int:
        """Number of spectral pixels."""
        return self.wavelength_nm.size

    @property
    def k_span_rad_per_nm(self) -> float:
        """Width ``Δk = k_max − k_min`` of the detector in wavenumber."""
        return float(self.k_uniform_rad_per_nm[-1] - self.k_uniform_rad_per_nm[0])

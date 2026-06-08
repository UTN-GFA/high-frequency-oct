"""Spectral processing for Optical Coherence Tomography (OCT).

Provides wavelength/wavenumber conversions and optical path difference
computation via zoom FFT on spectrometer irradiance data.
"""

import numpy as np
from numpy.typing import ArrayLike
from scipy.interpolate import interp1d
from scipy.signal import zoom_fft


class Spectrometer:
    """Spectral processor for OCT interferometry.

    Converts between wavelength and wavenumber domains and computes
    optical path differences (OPD) from irradiance measurements using
    a zoom FFT.

    Attributes:
        min_wavelength: Minimum wavelength in meters.
        max_wavelength: Maximum wavelength in meters.
        num_pixels: Number of sensor pixels.

    """

    def __init__(
        self, min_wavelength_nm: float, max_wavelength_nm: float, num_pixels: int
    ):
        """Initialize spectrometer with wavelength range and pixel count.

        Args:
            min_wavelength_nm: Minimum wavelength in nanometers.
            max_wavelength_nm: Maximum wavelength in nanometers.
            num_pixels: Number of sensor pixels.

        """
        self.min_wavelength = min_wavelength_nm * 1e-9
        self.max_wavelength = max_wavelength_nm * 1e-9
        self.num_pixels = num_pixels

    @property
    def min_wavenumber(self) -> float:
        """Minimum wavenumber corresponding to maximum wavelength.

        Returns:
            Minimum wavenumber in rad/m.

        """
        return 2 * np.pi / self.max_wavelength

    @property
    def max_wavenumber(self) -> float:
        """Maximum wavenumber corresponding to minimum wavelength.

        Returns:
            Maximum wavenumber in rad/m.

        """
        return 2 * np.pi / self.min_wavelength

    @property
    def min_opd(self) -> float:
        """Minimum optical path difference resolvable by the sensor.

        Returns:
            Minimum OPD in meters.

        """
        return self.num_pixels / (
            2 * (1 / self.min_wavelength - 1 / self.max_wavelength)
        )

    @property
    def max_opd(self) -> float:
        """Maximum optical path difference resolvable by the sensor.

        Returns:
            Maximum OPD in meters.

        """
        return 1 / (1 / self.min_wavelength - 1 / self.max_wavelength)

    @property
    def pixel_resolution(self) -> float:
        """Wavelength range covered by a single pixel.

        Returns:
            Pixel resolution in meters.

        """
        return (self.max_wavelength - self.min_wavelength) / self.num_pixels

    @property
    def wavelengths(self) -> np.ndarray:
        """Wavelength array spanning sensor range.

        Returns:
            Equally spaced wavelength array in meters.

        """
        return np.linspace(self.min_wavelength, self.max_wavelength, self.num_pixels)

    @property
    def wavelengths_eqspaced(self) -> np.ndarray:
        """Wavelength array spanning sensor range (equal spacing).

        Note:
            Identical to ``wavelengths``. Exists for API symmetry with
            ``wavenumbers_eqspaced``.

        Returns:
            Equally spaced wavelength array in meters.

        """
        return np.linspace(self.min_wavelength, self.max_wavelength, self.num_pixels)

    @property
    def wavenumbers(self) -> np.ndarray:
        """Wavenumber array derived from wavelengths.

        Returns:
            Wavenumber array in rad/m, ordered from min to max.

        """
        return np.flip(2 * np.pi / self.wavelengths)

    @property
    def wavenumbers_eqspaced(self) -> np.ndarray:
        """Wavenumber array with equal spacing.

        Returns:
            Equally spaced wavenumber array in rad/m.

        """
        return np.linspace(self.min_wavenumber, self.max_wavenumber, self.num_pixels)

    def optical_path_differences(
        self,
        irradiances: ArrayLike,
        min_opd: float | None = None,
        max_opd: float | None = None,
        length: int | None = None,
    ) -> np.ndarray:
        """Compute optical path differences from irradiance data.

        Interpolates irradiance to equal wavelength spacing, then applies
        a zoom FFT to extract the OPD spectrum.

        Args:
            irradiances: Measured irradiance values per pixel.
            min_opd: Minimum OPD to resolve in meters. Defaults to
                ``self.min_opd``.
            max_opd: Maximum OPD to resolve in meters. Defaults to
                ``self.max_opd``.
            length: Number of output OPD samples. Defaults to
                ``self.num_pixels``.

        Returns:
            Absolute OPD spectrum as a 1-D array.

        """
        min_opd = min_opd if min_opd is not None else self.min_opd
        max_opd = max_opd if max_opd is not None else self.max_opd
        length = length if length is not None else self.num_pixels

        irradiances = np.array(irradiances)
        irradiances_eqspaced = interp1d(self.wavelengths, irradiances)(
            self.wavelengths_eqspaced
        )

        return np.abs(
            zoom_fft(irradiances_eqspaced, [min_opd, max_opd], length, fs=length)
        )

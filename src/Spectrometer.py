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
        min_wavelength: Minimum wavelength in nanometers.
        max_wavelength: Maximum wavelength in nanometers.
        num_pixels: Number of sensor pixels.

    """

    def __init__(
        self,
        min_wavelength_nm: float,
        max_wavelength_nm: float,
        num_pixels: int,
        bit_depth: int = 16,
    ):
        """Initialize spectrometer with wavelength range and pixel count.

        Args:
            min_wavelength_nm: Minimum wavelength in nanometers.
            max_wavelength_nm: Maximum wavelength in nanometers.
            num_pixels: Number of sensor pixels.
            bit_depth: Number of bits in each value.

        """
        self._dtype: np.typing.DTypeLike | None = None
        self.min_wavelength_nm: float = min_wavelength_nm
        self.max_wavelength_nm: float = max_wavelength_nm
        self._min_opd_nm: float | None = None
        self._max_opd_nm: float | None = None
        self.num_pixels: int = num_pixels
        self.bit_depth: int = bit_depth
        self.frame: np.ndarray | None = None
        self.signal: np.ndarray | None = None
        self.acquisition_time: float = 0

    @property
    def dtype(self) -> np.typing.DTypeLike:
        """Data type for arrays based on bit depth.

        Returns:
            numpy dtype

        """
        if self._dtype is not None:
            return self._dtype
        if self.bit_depth > 96:
            return np.float128
        if self.bit_depth > 64:
            return np.float96
        if self.bit_depth > 32:
            return np.float64
        if self.bit_depth > 16:
            return np.float32
        return np.float16

    @dtype.setter
    def dtype(self, dtype: np.typing.DTypeLike):
        """Override the automatic dtype selection.

        Args:
            dtype: numpy dtype to use for arrays.

        """
        self._dtype = dtype

    @property
    def min_wavenumber(self) -> float:
        """Minimum wavenumber corresponding to maximum wavelength.

        Returns:
            Minimum wavenumber in rad/Mm.

        """
        return 2 * np.pi / self.max_wavelength_nm * 1e-15

    @property
    def max_wavenumber(self) -> float:
        """Maximum wavenumber corresponding to minimum wavelength.

        Returns:
            Maximum wavenumber in rad/Mm.

        """
        return 2 * np.pi / self.min_wavelength_nm * 1e-15

    @property
    def min_opd(self) -> float:
        """Minimum optical path difference resolvable by the sensor.

        Returns:
            Minimum OPD in nanometers.

        """
        if self._min_opd_nm is not None:
            return self._min_opd_nm
        return self.num_pixels / (
            2 * (1 / self.min_wavelength_nm - 1 / self.max_wavelength_nm)
        )

    @min_opd.setter
    def min_opd(self, min_opd_nm: float):
        """Set minimum optical path difference.

        Args:
            min_opd_nm: Minimum OPD in nanometers.

        """
        self._min_opd_nm = min_opd_nm

    @property
    def max_opd(self) -> float:
        """Maximum optical path difference resolvable by the sensor.

        Returns:
            Maximum OPD in nanometers.

        """
        if self._max_opd_nm is not None:
            return self._max_opd_nm
        return 1 / (1 / self.min_wavelength_nm - 1 / self.max_wavelength_nm)

    @max_opd.setter
    def max_opd(self, max_opd_nm: float):
        """Set maximum optical path difference.

        Args:
            nm: Maximum OPD in nanometers.

        """
        self.max_opd_nm = max_opd_nm

    @property
    def pixel_resolution(self) -> float:
        """Wavelength range covered by a single pixel.

        Returns:
            Pixel resolution in nanometers.

        """
        return (self.max_wavelength_nm - self.min_wavelength_nm) / self.num_pixels

    @property
    def wavelength(self) -> np.ndarray:
        """Wavelength array spanning sensor range.

        Returns:
            Wavelength array in nanometers.

        """
        return np.linspace(
            self.min_wavelength_nm, self.max_wavelength_nm, self.num_pixels, dtype=self.dtype
        )

    @property
    def wavelength_eqspaced(self) -> np.ndarray:
        """Wavelength array spanning sensor range (equal spacing).

        Returns:
            Equally spaced wavelength array in nanometers.

        """
        return np.linspace(
            self.min_wavelength_nm, self.max_wavelength_nm, self.num_pixels, dtype=self.dtype
        )

    @property
    def wavenumber(self) -> np.ndarray:
        """Wavenumber array derived from wavelength.

        Returns:
            Wavenumber array in rad/Mm, ordered from min to max.

        """
        return np.flip(2 * np.pi / self.wavelength * 1e-15)

    @property
    def wavenumber_eqspaced(self) -> np.ndarray:
        """Wavenumber array with equal spacing.

        Returns:
            Equally spaced wavenumber array in rad/Mm.

        """
        return np.linspace(
            self.min_wavenumber, self.max_wavenumber, self.num_pixels, dtype=self.dtype
        )

    def zoom_fft(
        self,
        signal: ArrayLike,
        length: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Compute optical path differences from irradiance data.

        Interpolates irradiance to equal wavelength spacing, then applies
        a zoom FFT to extract the OPD spectrum.

        Args:
            signal: Measured irradiance values per pixel.
            length: Number of output OPD samples. Defaults to
                ``self.num_pixels``.

        Returns:
            Tuple of (opds, spectrum) where:
                - opds: 1-D array with the OPD domain.
                - spectrum: Absolute OPD spectrum as a 1-D array.

        """
        length = length if length is not None else self.num_pixels

        signal = np.array(signal, dtype=self.dtype)
        signal_eqspaced = interp1d(self.wavenumber, signal)(
            self.wavenumber_eqspaced)

        opd = np.linspace(self.min_opd, self.max_opd,
                          length, dtype=self.dtype)

        spectrum = np.abs(
            np.fft.fft(signal_eqspaced, length)
            # zoom_fft(signal_eqspaced, [self.min_opd,self.max_opd], length)
        )

        return opd, spectrum

    def snap(self) -> np.ndarray:
        """Acquire a single spectral frame.

        Returns:
            Array of irradiance values, shape (num_pixels,).

        """
        self.frame = np.cos(self.wavelength)

        return self.frame

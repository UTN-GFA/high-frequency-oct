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
        self,
        min_wavelength_nm: float,
        max_wavelength_nm: float,
        num_pixels: int,
        bit_depth: int = 32,
    ):
        """Initialize spectrometer with wavelength range and pixel count.

        Args:
            min_wavelength_nm: Minimum wavelength in nanometers.
            max_wavelength_nm: Maximum wavelength in nanometers.
            num_pixels: Number of sensor pixels.
            bit_depth: Number of bits in each value.

        """
        self._dtype: np.typing.DTypeLike | None = None
        self._min_wavelength: float = min_wavelength_nm * 1e-9
        self._max_wavelength: float = max_wavelength_nm * 1e-9
        self._min_opd: float | None = None
        self._max_opd: float | None = None
        self.num_pixels: int = num_pixels
        self.bit_depth: int = bit_depth
        self.frame: np.ndarray | None = None
        self.signal: np.ndarray | None = None
        self.acquisition_time: float = 0

    @property
    def dtype(self) -> np.typing.DTypeLike:
        """Data type for arrays based on bit depth.

        Returns:
            numpy dtype: ``float64`` if bit_depth >= 64, ``float32``
            if >= 32, otherwise ``float16``.

        """
        if self._dtype is not None:
            return self._dtype
        if self.bit_depth >= 64:
            return np.float64
        if self.bit_depth >= 32:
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
    def min_wavelength(self) -> float:
        """Minimum wavelength in meters.

        Returns:
            Minimum wavelength in meters.

        """
        return self._min_wavelength

    @min_wavelength.setter
    def min_wavelength(self, nm: float):
        """Set minimum wavelength.

        Args:
            nm: Minimum wavelength in nanometers.

        """
        self._min_wavelength = nm * 1e-9

    @property
    def max_wavelength(self) -> float:
        """Maximum wavelength in meters.

        Returns:
            Maximum wavelength in meters.

        """
        return self._max_wavelength

    @max_wavelength.setter
    def max_wavelength(self, nm: float):
        """Set maximum wavelength.

        Args:
            nm: Maximum wavelength in nanometers.

        """
        self._max_wavelength = nm * 1e-9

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
        if self._min_opd is not None:
            return self._min_opd
        return self.num_pixels / (
            2 * (1 / self.min_wavelength - 1 / self.max_wavelength)
        )

    @min_opd.setter
    def min_opd(self, nm: float):
        """Set minimum optical path difference.

        Args:
            nm: Minimum OPD in nanometers.

        """
        self._min_opd = nm * 1e-9

    @property
    def max_opd(self) -> float:
        """Maximum optical path difference resolvable by the sensor.

        Returns:
            Maximum OPD in meters.

        """
        if self._max_opd is not None:
            return self._max_opd
        return 1 / (1 / self.min_wavelength - 1 / self.max_wavelength)

    @max_opd.setter
    def max_opd(self, nm: float):
        """Set maximum optical path difference.

        Args:
            nm: Maximum OPD in nanometers.

        """
        self._max_opd = nm * 1e-9

    @property
    def pixel_resolution(self) -> float:
        """Wavelength range covered by a single pixel.

        Returns:
            Pixel resolution in meters.

        """
        return (self.max_wavelength - self.min_wavelength) / self.num_pixels

    @property
    def wavelength(self) -> np.ndarray:
        """Wavelength array spanning sensor range.

        Returns:
            Wavelength array in meters.

        """
        return np.linspace(
            self.min_wavelength, self.max_wavelength, self.num_pixels, dtype=self.dtype
        )

    @property
    def wavelength_eqspaced(self) -> np.ndarray:
        """Wavelength array spanning sensor range (equal spacing).

        Returns:
            Equally spaced wavelength array in meters.

        """
        return np.linspace(
            self.min_wavelength, self.max_wavelength, self.num_pixels, dtype=self.dtype
        )

    @property
    def wavenumber(self) -> np.ndarray:
        """Wavenumber array derived from wavelength.

        Returns:
            Wavenumber array in rad/m, ordered from min to max.

        """
        return np.flip(2 * np.pi / self.wavelength)

    @property
    def wavenumbers_eqspaced(self) -> np.ndarray:
        """Wavenumber array with equal spacing.

        Returns:
            Equally spaced wavenumber array in rad/m.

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
        signal_eqspaced = interp1d(self.wavelength, signal)(
            self.wavelength_eqspaced)

        opds = np.linspace(self.min_opd, self.max_opd,
                           length, dtype=self.dtype)

        spectrum = np.abs(
            np.fft.fft(signal_eqspaced, length)
            # zoom_fft(signal_eqspaced, [self.min_opd,self.max_opd], length)
        )

        return opds, spectrum

    def snap(self) -> np.ndarray:
        """Acquire a single spectral frame.

        Returns:
            Array of irradiance values, shape (num_pixels,).

        """
        self.frame = np.cos(self.wavelength)

        return self.frame

"""The transform pipeline: background, resampling, CZT, magnitude and peaks.

``Processor`` precomputes everything that depends only on the axis and the
configuration, and is immutable afterwards, so several threads can share it.
``process(frame)`` is exactly ``peaks(spectra(frame.lines))``.
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from numpy.typing import ArrayLike

from hfoct.processing.axis import SpectralAxis, check_real_array
from hfoct.processing.background import BackgroundReference
from hfoct.processing.config import ProcessingConfig, ResolvedConfig
from hfoct.processing.czt import ChirpZ
from hfoct.processing.errors import ProcessingConfigError, ProcessingInputError
from hfoct.spectrometer import Frame

logger = logging.getLogger(__name__)

PROCESSING_VERSION = 1
"""Version of the processing algorithm, saved with every measurement."""
FRAME_MEAN_LINES = 100
"""Window of ``background_mode="frame_mean"``, in lines: one grabber block (A5).

Changing it changes ``PROCESSING_VERSION``.
"""
DEFAULT_CHUNK_LINES = 1024
"""Default ``chunk_lines`` of ``spectra()`` and ``peaks_from_lines()`` (E6)."""

_DEFAULT_CONFIG = ProcessingConfig()


def _readonly[T: np.ndarray](array: T) -> T:
    array.flags.writeable = False
    return array


class Peaks(NamedTuple):
    """Maximum of each line of the transform.

    Every array has the shape ``spectra.shape[:-1]`` and is read-only.

    Attributes:
        opd_nm: OPD of the maximum, ``float64``. ``NaN`` where the line has
            non-finite values (E3).
        amplitude: Value of the transform at the maximum, in counts,
            ``float64``.
        index: Index of the maximum in ``opd_nm`` of the configuration,
            ``intp``. ``0`` or ``length_opd − 1`` mark a peak on the edge (E5).

    """

    opd_nm: np.ndarray
    amplitude: np.ndarray
    index: np.ndarray


@dataclass(frozen=True, eq=False)
class ProcessedFrame:
    """Transform and peaks of a ``Frame``. Arrays are read-only.

    Attributes:
        frame: Source frame.
        opd_nm: OPD of each bin; the same array as ``resolved.opd_nm``.
        spectra: ``|X| / n_k`` of each line, in counts,
            ``(n_lines, length_opd)`` ``float64``.
        peak_opd_nm: OPD of the maximum of each line, ``(n_lines,)``.
        peak_amplitude: Value of ``spectra`` at that maximum, ``(n_lines,)``.
        peak_index: Index of that maximum, ``(n_lines,)`` ``intp``.
        resolved: Configuration it was computed with. Compare with ``is``.
        background_stale: With ``background_mode="reference"``, true if the
            frame settings differ from the background ones (W3). The
            subtraction is applied anyway.

    """

    frame: Frame
    opd_nm: np.ndarray
    spectra: np.ndarray
    peak_opd_nm: np.ndarray
    peak_amplitude: np.ndarray
    peak_index: np.ndarray
    resolved: ResolvedConfig
    background_stale: bool

    def __post_init__(self) -> None:
        """Make every array read-only."""
        for array in (
            self.opd_nm,
            self.spectra,
            self.peak_opd_nm,
            self.peak_amplitude,
            self.peak_index,
        ):
            array.flags.writeable = False


def _check_chunk_lines(chunk_lines: int) -> int:
    if (
        not isinstance(chunk_lines, (int, np.integer))
        or isinstance(chunk_lines, bool)
        or chunk_lines < 1
    ):
        msg = f"chunk_lines debe ser un entero ≥ 1 (se recibió {chunk_lines!r})"
        raise ProcessingInputError(msg)
    return int(chunk_lines)


def _window_means(windows: np.ndarray) -> np.ndarray:
    """Mean over axis 1 of ``(n_windows, n, n_k)``, ignoring non-finite lines.

    Returns:
        ``(n_windows, n_k)``. A window without finite lines gives ``NaN``.

    """
    means = windows.mean(axis=1)
    for i in np.flatnonzero(~np.isfinite(means).all(axis=-1)):
        finite_rows = np.isfinite(windows[i]).all(axis=-1)
        means[i] = windows[i][finite_rows].mean(axis=0) if finite_rows.any() else np.nan
    return means


def _subtract_frame_mean(y: np.ndarray) -> None:
    """Subtract window means in place from a portion aligned to the windows (A5).

    Full windows of ``FRAME_MEAN_LINES`` lose their own mean. Trailing lines
    that do not fill a window lose the mean of the last full window; if there is
    no full window, every line loses the mean of the whole portion.
    """
    n_lines = y.shape[0]
    n_windows = n_lines // FRAME_MEAN_LINES
    if n_windows == 0:
        y -= _window_means(y[np.newaxis])[0]
        return
    full = n_windows * FRAME_MEAN_LINES
    windows = y[:full].reshape(n_windows, FRAME_MEAN_LINES, -1)
    means = _window_means(windows)
    windows -= means[:, np.newaxis, :]
    if full < n_lines:
        y[full:] -= means[-1]


class Processor:
    """Immutable pipeline from raw lines to the transform and its peaks.

    Steps, per line: subtract the background according to ``background_mode``,
    resample to uniform k with precomputed linear weights, CZT in ``complex64``
    over ``[min_opd, max_opd)``, magnitude divided by ``n_k`` in ``float64``,
    and ``argmax``. Build a new one when the configuration or the axis change.

    The background is subtracted after resampling. Both steps are linear, so
    the result equals subtracting before, up to rounding, and the uniform-k
    background is computed once.

    Attributes:
        axis: Wavenumber axis.
        config: Configuration, with its ``None`` values.
        resolved: Concrete configuration and derived values.
        background: Reference background, or ``None``.
        opd_nm: OPD of each bin, the same array as ``resolved.opd_nm``.

    """

    def __init__(
        self,
        wavelength_nm: ArrayLike,
        config: ProcessingConfig = _DEFAULT_CONFIG,
        background: BackgroundReference | None = None,
    ) -> None:
        """Build the axis, resolve the configuration and precompute everything.

        Args:
            wavelength_nm: Calibrated wavelength of each pixel, increasing.
            config: Processing configuration.
            background: Reference background. Only used with
                ``background_mode="reference"``.

        Raises:
            ProcessingInputError: If ``wavelength_nm`` is invalid (E1).
            ProcessingConfigError: If the band does not fit the axis (C5, C6),
                or ``background_mode="reference"`` has no background of
                ``n_pixels`` values (C9).

        """
        axis = SpectralAxis.from_wavelength(wavelength_nm)
        resolved = config.resolve(axis)
        mode = config.background_mode
        if mode == "reference":
            if background is None:
                msg = "Falta capturar el fondo de referencia"
                raise ProcessingConfigError(msg, field="background_mode")
            if background.n_pixels != axis.n_pixels:
                msg = (
                    f"El fondo de referencia tiene {background.n_pixels} píxeles "
                    f"y el equipo {axis.n_pixels}: hay que capturarlo de nuevo"
                )
                raise ProcessingConfigError(msg, field="background_mode")

        self._axis = axis
        self._config = config
        self._resolved = resolved
        self._background = background
        self._mode = mode
        self._n_pixels = axis.n_pixels
        self._length_opd = resolved.length_opd

        # Linear interpolation from the pixels (k decreasing) to the uniform
        # grid: y_j = x[i0_j]·(1 − w_j) + x[i1_j]·w_j, with k[i0] ≤ k_j ≤ k[i1].
        n = axis.n_pixels
        k_ascending = axis.k_pixel_rad_per_nm[::-1]
        k_uniform = axis.k_uniform_rad_per_nm
        low = np.clip(
            np.searchsorted(k_ascending, k_uniform, side="right") - 1, 0, n - 2
        )
        k_low = k_ascending[low]
        k_high = k_ascending[low + 1]
        weight = np.clip((k_uniform - k_low) / (k_high - k_low), 0.0, 1.0)
        self._i0 = _readonly(n - 1 - low)
        self._i1 = _readonly(n - 2 - low)
        self._w1 = _readonly(weight)
        self._w0 = _readonly(1.0 - weight)

        self._background_k = None
        if mode == "reference" and background is not None:
            self._background_k = _readonly(
                self._gather(background.counts[np.newaxis])[0]
            )

        dk = axis.dk_rad_per_nm
        self._czt = ChirpZ(
            axis.n_k,
            resolved.length_opd,
            resolved.min_opd_nm * dk,
            resolved.opd_step_nm * dk,
            scale=1.0 / axis.n_k,
        )
        logger.debug(
            "Processor: config=%s band=[%.1f, %.1f) nm length_opd=%d step=%.1f nm "
            "resolution=%.1f nm fft_length=%d warnings=%s",
            config,
            resolved.min_opd_nm,
            resolved.max_opd_nm,
            resolved.length_opd,
            resolved.opd_step_nm,
            resolved.axial_resolution_nm,
            self._czt.fft_length,
            resolved.warnings,
        )

    @property
    def axis(self) -> SpectralAxis:
        """Wavenumber axis."""
        return self._axis

    @property
    def config(self) -> ProcessingConfig:
        """Configuration, with its ``None`` values."""
        return self._config

    @property
    def resolved(self) -> ResolvedConfig:
        """Concrete configuration and derived values."""
        return self._resolved

    @property
    def background(self) -> BackgroundReference | None:
        """Reference background, or ``None``."""
        return self._background

    @property
    def opd_nm(self) -> np.ndarray:
        """OPD of each bin, the same array as ``resolved.opd_nm``."""
        return self._resolved.opd_nm

    @property
    def n_pixels(self) -> int:
        """Pixels per input line."""
        return self._n_pixels

    @property
    def length_opd(self) -> int:
        """Bins per transformed line."""
        return self._length_opd

    def process(self, frame: Frame) -> ProcessedFrame:
        """Transform the lines of a frame and locate their peaks.

        Args:
            frame: Frame read from the spectrometer.

        Returns:
            The transform, the peaks and the configuration used.

        Raises:
            ProcessingInputError: If the lines do not have ``n_pixels`` pixels
                (E2).

        """
        spectra = self.spectra(frame.lines)
        peaks = self.peaks(spectra)
        stale = (
            self._mode == "reference"
            and self._background is not None
            and not self._background.matches(frame.settings)
        )
        return ProcessedFrame(
            frame=frame,
            opd_nm=self._resolved.opd_nm,
            spectra=spectra,
            peak_opd_nm=peaks.opd_nm,
            peak_amplitude=peaks.amplitude,
            peak_index=peaks.index,
            resolved=self._resolved,
            background_stale=stale,
        )

    def spectra(
        self, lines: ArrayLike, *, chunk_lines: int = DEFAULT_CHUNK_LINES
    ) -> np.ndarray:
        """Transform lines with arbitrary leading dimensions.

        Args:
            lines: Counts ``(..., n_pixels)``, of any real dtype. With
                ``"frame_mean"``, axis ``-2`` holds consecutive lines.
            chunk_lines: Lines processed together, to bound the transient
                memory. With ``"frame_mean"`` it is rounded down to a multiple
                of 100 (at least 100). It does not change the result.

        Returns:
            ``(..., length_opd)`` ``float64``, read-only. Lines with non-finite
            values give a row of ``NaN`` (E3).

        Raises:
            ProcessingInputError: If ``lines`` is not a real array ending in
                ``n_pixels``, or ``chunk_lines`` is not an integer ≥ 1 (E2).

        """
        array = self._check_lines(lines)
        chunk_lines = _check_chunk_lines(chunk_lines)
        out = np.empty((self._n_rows(array), self._length_opd), dtype=np.float64)
        for start, resampled in self._portions(array, chunk_lines):
            self._transform_into(resampled, out[start : start + resampled.shape[0]])
        return _readonly(out.reshape(*array.shape[:-1], self._length_opd))

    def peaks(self, spectra: ArrayLike) -> Peaks:
        """Locate the maximum of each transformed line.

        Args:
            spectra: Transform ``(..., length_opd)``, as returned by
                :meth:`spectra`.

        Returns:
            The peaks, with the shape ``spectra.shape[:-1]``.

        Raises:
            ProcessingInputError: If ``spectra`` is not a real array ending in
                ``length_opd``.

        """
        array = check_real_array(spectra, "spectra")
        if array.ndim == 0 or array.shape[-1] != self._length_opd:
            msg = (
                f"spectra debe terminar en {self._length_opd} bins, "
                f"se recibió la forma {array.shape}"
            )
            raise ProcessingInputError(msg)
        index = np.array(np.argmax(array, axis=-1), dtype=np.intp)
        amplitude = np.array(
            np.take_along_axis(array, index[..., np.newaxis], axis=-1)[..., 0],
            dtype=np.float64,
        )
        opd = np.array(self._resolved.opd_nm[index], dtype=np.float64)
        opd[~np.isfinite(amplitude)] = np.nan
        return Peaks(_readonly(opd), _readonly(amplitude), _readonly(index))

    def peaks_from_lines(
        self, lines: ArrayLike, *, chunk_lines: int = DEFAULT_CHUNK_LINES
    ) -> Peaks:
        """Locate the peaks without keeping the transform.

        Processes ``chunk_lines`` lines at a time and keeps only the peaks, so
        the memory stays bounded for long takes. The result equals
        ``peaks(spectra(lines))``.

        Args:
            lines: Counts ``(..., n_pixels)``, of any real dtype.
            chunk_lines: Lines processed together; it does not change the
                result.

        Returns:
            The peaks, with the shape ``lines.shape[:-1]``.

        Raises:
            ProcessingInputError: If ``lines`` is not a real array ending in
                ``n_pixels``, or ``chunk_lines`` is not an integer ≥ 1 (E2).

        """
        array = self._check_lines(lines)
        chunk_lines = _check_chunk_lines(chunk_lines)
        n_rows = self._n_rows(array)
        opd = np.empty(n_rows, dtype=np.float64)
        amplitude = np.empty(n_rows, dtype=np.float64)
        index = np.empty(n_rows, dtype=np.intp)
        for start, resampled in self._portions(array, chunk_lines):
            block = np.empty((resampled.shape[0], self._length_opd), dtype=np.float64)
            self._transform_into(resampled, block)
            found = self.peaks(block)
            stop = start + resampled.shape[0]
            opd[start:stop] = found.opd_nm
            amplitude[start:stop] = found.amplitude
            index[start:stop] = found.index
        shape = array.shape[:-1]
        return Peaks(
            _readonly(opd.reshape(shape)),
            _readonly(amplitude.reshape(shape)),
            _readonly(index.reshape(shape)),
        )

    def resample(self, lines: ArrayLike) -> np.ndarray:
        """Return the signal that enters the transform, for inspection.

        That is the lines with the background of ``background_mode``
        subtracted, resampled to uniform k.

        Args:
            lines: Counts ``(..., n_pixels)``, of any real dtype.

        Returns:
            ``(..., n_k)`` ``float64`` on ``axis.k_uniform_rad_per_nm``,
            read-only.

        Raises:
            ProcessingInputError: If ``lines`` is not a real array ending in
                ``n_pixels`` (E2).

        """
        array = self._check_lines(lines)
        n_rows = self._n_rows(array)
        out = np.empty((n_rows, self._axis.n_k), dtype=np.float64)
        for start, resampled in self._portions(array, max(n_rows, 1)):
            out[start : start + resampled.shape[0]] = resampled
        return _readonly(out.reshape(*array.shape[:-1], self._axis.n_k))

    # Internals ------------------------------------------------------------

    def _check_lines(self, lines: ArrayLike) -> np.ndarray:
        array = check_real_array(lines, "lines")
        if array.ndim == 0 or array.shape[-1] != self._n_pixels:
            msg = (
                f"Las líneas deben terminar en {self._n_pixels} píxeles, "
                f"se recibió la forma {array.shape}"
            )
            raise ProcessingInputError(msg)
        return array

    def _n_rows(self, array: np.ndarray) -> int:
        return array.size // self._n_pixels

    def _gather(self, rows: np.ndarray) -> np.ndarray:
        """Resample ``(n_rows, n_pixels)`` to ``(n_rows, n_k)`` in float64."""
        out = np.multiply(rows[:, self._i0], self._w0, dtype=np.float64)
        out += rows[:, self._i1] * self._w1
        return out

    def _portions(
        self, array: np.ndarray, chunk_lines: int
    ) -> Iterator[tuple[int, np.ndarray]]:
        """Yield ``(first row, resampled lines minus background)`` by portions.

        Rows are counted on ``array`` flattened to ``(-1, n_pixels)``.
        """
        n_rows = self._n_rows(array)
        if n_rows == 0:
            return
        if self._mode != "frame_mean":
            rows = array.reshape(n_rows, self._n_pixels)
            for start in range(0, n_rows, chunk_lines):
                resampled = self._gather(rows[start : start + chunk_lines])
                if self._background_k is not None:
                    resampled -= self._background_k
                yield start, resampled
            return

        n_lines = array.shape[-2] if array.ndim > 1 else 1
        blocks = array.reshape(n_rows // n_lines, n_lines, self._n_pixels)
        step = max(FRAME_MEAN_LINES, chunk_lines // FRAME_MEAN_LINES * FRAME_MEAN_LINES)
        full = n_lines // FRAME_MEAN_LINES * FRAME_MEAN_LINES
        starts = list(range(0, full, step)) or [0]
        bounds = [(start, min(start + step, full)) for start in starts[:-1]] + [
            (starts[-1], n_lines)
        ]
        for block_index, block in enumerate(blocks):
            for start, stop in bounds:
                resampled = self._gather(block[start:stop])
                _subtract_frame_mean(resampled)
                yield block_index * n_lines + start, resampled

    def _transform_into(self, resampled: np.ndarray, out: np.ndarray) -> None:
        """Write ``|CZT|/n_k`` of resampled rows into ``out``; ``NaN`` rows (E3)."""
        self._czt.magnitude(resampled, out)
        bad = ~np.isfinite(resampled).all(axis=-1)
        if bad.any():
            out[bad] = np.nan

"""Immutable data types of the spectrometer module.

All are frozen dataclasses. The ones holding arrays use ``eq=False`` (the
generated ``==`` fails on ``ndarray``) and mark their arrays read-only when
created, so they cross threads without copies or locks. The arrays are not
copied: the producer hands them over and must not keep writing to them.
"""

from dataclasses import dataclass

import numpy as np

from hfoct.spectrometer.settings import SensorSettings

COUNTS_DTYPE = np.dtype(np.uint16)
TIMES_DTYPE = np.dtype(np.float64)
_LINES_NDIM = 2


def _check_ndarray(name: str, value: object) -> np.ndarray:
    if not isinstance(value, np.ndarray):
        msg = f"{name} must be a numpy.ndarray, got {type(value).__name__}"
        raise TypeError(msg)
    return value


def _check_counts(name: str, value: object) -> np.ndarray:
    array = _check_ndarray(name, value)
    if array.ndim != _LINES_NDIM:
        msg = f"{name} must be 2-D (lines, pixels), got shape {array.shape}"
        raise ValueError(msg)
    if array.dtype != COUNTS_DTYPE:
        msg = f"{name} must be uint16 counts, got {array.dtype}"
        raise ValueError(msg)
    if not array.flags.c_contiguous:
        msg = f"{name} must be C-contiguous"
        raise ValueError(msg)
    return array


def _freeze(*arrays: np.ndarray) -> None:
    for array in arrays:
        array.flags.writeable = False


@dataclass(frozen=True, eq=False)
class SpectrometerInfo:
    """Description of the connected spectrometer and its calibration.

    Attributes:
        camera_id: IMAQ identifier, or ``"sim"`` for the simulator.
        model: Human readable model name.
        n_pixels: Spectral pixels (2048).
        wavelength_nm: Calibrated wavelength of each pixel, ``(n_pixels,)``,
            increasing with the index. Read-only.
        calibration: Coefficients of the pixel to wavelength polynomial, in
            increasing powers of the pixel index.
        calibration_source: Origin of the calibration, saved with the data.
        calibration_date: ISO 8601 date of the calibration, if known.
        lines_per_frame: Lines per grabber block (``L``), read on connect.
        bits_per_pixel: ``IMG_ATTR_BITSPERPIXEL`` reported by the grabber.
        grabber_serial: Serial number of the board, or ``None`` when simulated.
        max_read_lines: Maximum lines of one ``read_lines()`` within the memory
            budget (A7).

    """

    camera_id: str
    model: str
    n_pixels: int
    wavelength_nm: np.ndarray
    calibration: tuple[float, ...]
    calibration_source: str
    calibration_date: str | None
    lines_per_frame: int
    bits_per_pixel: int
    grabber_serial: str | None
    max_read_lines: int

    def __post_init__(self) -> None:
        """Check the wavelength axis and make it read-only.

        Raises:
            TypeError: If ``wavelength_nm`` is not an ``ndarray``.
            ValueError: If ``wavelength_nm`` does not have shape ``(n_pixels,)``.

        """
        wavelength = _check_ndarray("wavelength_nm", self.wavelength_nm)
        if wavelength.shape != (self.n_pixels,):
            msg = (
                f"wavelength_nm must have shape ({self.n_pixels},), "
                f"got {wavelength.shape}"
            )
            raise ValueError(msg)
        _freeze(wavelength)


@dataclass(frozen=True, eq=False)
class Frame:
    """Consecutive lines read with a single sensor configuration.

    Attributes:
        lines: ADC counts, ``(n_lines, n_pixels)`` ``uint16``, C-contiguous and
            read-only.
        line_times_s: End of each line period in ``time.perf_counter()``
            seconds, ``(n_lines,)`` ``float64``, read-only. Reconstructed from
            the line index (A6).
        settings: Settings in force during the whole read.
        lost_lines: Lines overwritten in the ring between the previous
            ``Frame`` of the same stream and the last line of this one,
            internal gaps included.
        sequence: Index of this ``Frame`` within its stream, from 0.

    """

    lines: np.ndarray
    line_times_s: np.ndarray
    settings: SensorSettings
    lost_lines: int
    sequence: int

    def __post_init__(self) -> None:
        """Check shapes and dtypes and make the arrays read-only.

        Raises:
            TypeError: If an array field is not an ``ndarray``.
            ValueError: If ``lines`` is not 2-D, ``uint16`` and C-contiguous,
                or ``line_times_s`` is not ``float64`` of shape ``(n_lines,)``.

        """
        lines = _check_counts("lines", self.lines)
        times = _check_ndarray("line_times_s", self.line_times_s)
        if times.shape != (lines.shape[0],):
            msg = (
                f"line_times_s must have shape ({lines.shape[0]},), "
                f"got {times.shape}"
            )
            raise ValueError(msg)
        if times.dtype != TIMES_DTYPE:
            msg = f"line_times_s must be float64, got {times.dtype}"
            raise ValueError(msg)
        _freeze(lines, times)

    @property
    def n_lines(self) -> int:
        """Number of lines in the frame."""
        return self.lines.shape[0]

    @property
    def n_pixels(self) -> int:
        """Number of spectral pixels per line."""
        return self.lines.shape[1]


@dataclass(frozen=True)
class StreamStatus:
    """Counters of a ``FrameStream``.

    Attributes:
        lines_per_frame: Lines per grabber block (``L``).
        buffer_frames: Blocks in the ring buffer.
        hold_time_s: Ring retention, ``buffer_frames · L · ltm``.
        acquired_frames: Blocks acquired by the grabber since the start.
        unread_frames: Blocks acquired and not read yet.
        fill_ratio: ``unread_frames / buffer_frames``; close to 1 anticipates
            losses.
        lost_lines_total: Lines overwritten before being read.
        skipped_lines_total: Lines dropped on purpose by ``read_latest()``.
        grabber_lost_frames: Increase of ``IMG_ATTR_LOST_FRAMES`` since start.

    """

    lines_per_frame: int
    buffer_frames: int
    hold_time_s: float
    acquired_frames: int
    unread_frames: int
    fill_ratio: float
    lost_lines_total: int
    skipped_lines_total: int
    grabber_lost_frames: int


@dataclass(frozen=True)
class DeviceIdentity:
    """What ``driver.open()`` learns about the device. Internal type.

    Attributes:
        camera_id: IMAQ identifier, or ``"sim"``.
        model: Human readable model name.
        n_pixels: Spectral pixels.
        lines_per_frame: Lines per grabber block (``L``).
        bits_per_pixel: ``IMG_ATTR_BITSPERPIXEL`` of the grabber.
        bytes_per_pixel: ``IMG_ATTR_BYTESPERPIXEL`` of the grabber.
        grabber_serial: Serial number of the board, or ``None``.

    """

    camera_id: str
    model: str
    n_pixels: int
    lines_per_frame: int
    bits_per_pixel: int
    bytes_per_pixel: int
    grabber_serial: str | None


@dataclass(frozen=True, eq=False)
class RawBlock:
    """Consecutive grabber blocks returned by ``driver.read()``. Internal type.

    Attributes:
        first_frame: Index of the first block since the stream started.
        lines: Counts of ``k`` blocks, ``(k · L, n_pixels)`` ``uint16``,
            C-contiguous and read-only.

    """

    first_frame: int
    lines: np.ndarray

    def __post_init__(self) -> None:
        """Check the counts array and make it read-only.

        Raises:
            TypeError: If ``lines`` is not an ``ndarray``.
            ValueError: If ``lines`` is not 2-D, ``uint16`` and C-contiguous.

        """
        _freeze(_check_counts("lines", self.lines))

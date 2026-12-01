"""Tests of the spectrometer data types: immutability, read-only arrays, shapes."""

import dataclasses

import numpy as np
import pytest

from hfoct.spectrometer import DEFAULT_SETTINGS, Frame, SpectrometerInfo, StreamStatus
from hfoct.spectrometer.types import DeviceIdentity, RawBlock

N_LINES = 100
N_PIXELS = 2048


def make_frame(
    lines: np.ndarray | None = None, times: np.ndarray | None = None
) -> Frame:
    """Build a valid Frame, optionally replacing its arrays."""
    if lines is None:
        lines = np.zeros((N_LINES, N_PIXELS), dtype=np.uint16)
    if times is None:
        times = np.arange(lines.shape[0], dtype=np.float64) * 1e-4
    return Frame(
        lines=lines,
        line_times_s=times,
        settings=DEFAULT_SETTINGS,
        lost_lines=0,
        sequence=0,
    )


def make_info(wavelength: np.ndarray | None = None) -> SpectrometerInfo:
    """Build a valid simulated SpectrometerInfo."""
    if wavelength is None:
        wavelength = np.linspace(794.0, 885.0, N_PIXELS)
    return SpectrometerInfo(
        camera_id="sim",
        model="Cobra SRC (simulado)",
        n_pixels=N_PIXELS,
        wavelength_nm=wavelength,
        calibration=(794.223, 0.0462979, -2.60004e-6, -1.48385e-11),
        calibration_source="test",
        calibration_date=None,
        lines_per_frame=N_LINES,
        bits_per_pixel=12,
        grabber_serial=None,
        max_read_lines=524_288,
    )


def test_frame_shape_and_dtypes() -> None:
    """Frame keeps (n_lines, n_pixels) uint16 counts and (n_lines,) times."""
    frame = make_frame()
    assert frame.lines.shape == (N_LINES, N_PIXELS)
    assert frame.lines.dtype == np.uint16
    assert frame.line_times_s.shape == (N_LINES,)
    assert frame.line_times_s.dtype == np.float64
    assert frame.n_lines == N_LINES
    assert frame.n_pixels == N_PIXELS
    assert frame.lines.flags.c_contiguous


def test_frame_arrays_are_read_only() -> None:
    """Writing to a Frame array raises."""
    frame = make_frame()
    with pytest.raises(ValueError, match="read-only"):
        frame.lines[0, 0] = 1
    with pytest.raises(ValueError, match="read-only"):
        frame.line_times_s[0] = 1.0


def test_frame_is_frozen_and_compares_by_identity() -> None:
    """Fields cannot be reassigned, and == does not touch the arrays."""
    frame = make_frame()
    with pytest.raises(dataclasses.FrozenInstanceError):
        frame.sequence = 1  # type: ignore[misc]
    assert frame == frame  # noqa: PLR0124
    assert frame != make_frame()


@pytest.mark.parametrize(
    "lines",
    [
        np.zeros(N_PIXELS, dtype=np.uint16),
        np.zeros((N_LINES, N_PIXELS), dtype=np.float64),
        np.zeros((N_LINES, N_PIXELS), dtype=np.int16),
        np.zeros((N_PIXELS, N_LINES), dtype=np.uint16).T,
    ],
    ids=["1-D", "float", "int16", "non-contiguous"],
)
def test_frame_rejects_bad_lines(lines: np.ndarray) -> None:
    """Counts must be 2-D, uint16 and C-contiguous; nothing is converted."""
    times = np.zeros(lines.shape[0], dtype=np.float64)
    with pytest.raises(ValueError, match="lines"):
        make_frame(lines, times)


def test_frame_rejects_mismatched_times() -> None:
    """line_times_s needs one float64 per line."""
    lines = np.zeros((N_LINES, N_PIXELS), dtype=np.uint16)
    with pytest.raises(ValueError, match="line_times_s"):
        make_frame(lines, np.zeros(N_LINES - 1))
    with pytest.raises(ValueError, match="line_times_s"):
        make_frame(lines, np.zeros(N_LINES, dtype=np.float32))


def test_frame_rejects_non_arrays() -> None:
    """Lists are not accepted as arrays."""
    with pytest.raises(TypeError, match="lines"):
        make_frame([[0]], np.zeros(1))  # type: ignore[arg-type]


def test_spectrometer_info_wavelength_read_only() -> None:
    """The wavelength axis is read-only and must have n_pixels values."""
    info = make_info()
    with pytest.raises(ValueError, match="read-only"):
        info.wavelength_nm[0] = 0.0
    with pytest.raises(dataclasses.FrozenInstanceError):
        info.n_pixels = 1  # type: ignore[misc]
    with pytest.raises(ValueError, match="wavelength_nm"):
        make_info(np.zeros(N_PIXELS - 1))


def test_raw_block_read_only() -> None:
    """RawBlock counts are read-only and validated like Frame.lines."""
    block = RawBlock(first_frame=3, lines=np.zeros((200, N_PIXELS), np.uint16))
    with pytest.raises(ValueError, match="read-only"):
        block.lines[0, 0] = 1
    with pytest.raises(ValueError, match="uint16"):
        RawBlock(first_frame=0, lines=np.zeros((100, N_PIXELS)))


def test_value_types_are_frozen_and_comparable() -> None:
    """StreamStatus and DeviceIdentity have no arrays and compare by value."""
    status = StreamStatus(
        lines_per_frame=100,
        buffer_frames=50,
        hold_time_s=0.5,
        acquired_frames=10,
        unread_frames=2,
        fill_ratio=0.04,
        lost_lines_total=0,
        skipped_lines_total=0,
        grabber_lost_frames=0,
    )
    assert status == dataclasses.replace(status)
    with pytest.raises(dataclasses.FrozenInstanceError):
        status.fill_ratio = 1.0  # type: ignore[misc]

    identity = DeviceIdentity("sim", "Cobra", N_PIXELS, N_LINES, 12, 2, None)
    assert identity == DeviceIdentity("sim", "Cobra", N_PIXELS, N_LINES, 12, 2, None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        identity.model = "x"  # type: ignore[misc]

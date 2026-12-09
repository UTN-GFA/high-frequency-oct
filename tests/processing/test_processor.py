"""Tests of Processor: CZT accuracy, recovered OPD, background, shapes and errors."""

import dataclasses
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from scipy.signal import ZoomFFT

from hfoct.processing import (
    FRAME_MEAN_LINES,
    PROCESSING_VERSION,
    BackgroundReference,
    Peaks,
    ProcessedFrame,
    ProcessingConfig,
    ProcessingConfigError,
    ProcessingInputError,
    Processor,
)
from hfoct.spectrometer import DEFAULT_SETTINGS, SimulationModel
from tests.processing.synthetic import interferogram, make_frame

OTHER_SETTINGS = dataclasses.replace(DEFAULT_SETTINGS, gain=100)


def zoom_fft_reference(processor: Processor, lines: np.ndarray) -> np.ndarray:
    """``|ZoomFFT|/n_k`` in float64 of the resampled lines (A2)."""
    resolved = processor.resolved
    axis = processor.axis
    transform = ZoomFFT(
        axis.n_k,
        [resolved.min_opd_nm / (2 * np.pi), resolved.max_opd_nm / (2 * np.pi)],
        resolved.length_opd,
        fs=1 / axis.dk_rad_per_nm,
        endpoint=False,
    )
    return np.abs(transform(processor.resample(lines), axis=-1)) / axis.n_k


def test_constants() -> None:
    """Version and window constants of the entregable 1."""
    assert PROCESSING_VERSION == 1
    assert FRAME_MEAN_LINES == 100


# CZT against scipy.signal.ZoomFFT --------------------------------------------


@pytest.mark.parametrize(
    "config",
    [
        pytest.param(ProcessingConfig(), id="default-2048"),
        pytest.param(
            ProcessingConfig(min_opd_nm=1e5, max_opd_nm=3e6, length_opd=8192),
            id="0.1-3mm-8192",
        ),
        pytest.param(ProcessingConfig.with_opd_step(100.0, 1.2e6, 3.0e6), id="18000"),
        pytest.param(
            ProcessingConfig(min_opd_nm=0.0, max_opd_nm=6.8e6, length_opd=2048),
            id="from-zero",
        ),
        pytest.param(
            ProcessingConfig(min_opd_nm=4e6, max_opd_nm=4.2e6, length_opd=8192),
            id="narrow-8192",
        ),
    ],
)
def test_czt_matches_zoom_fft(
    wavelength_nm: np.ndarray, k_pixel: np.ndarray, config: ProcessingConfig
) -> None:
    """The complex64 CZT matches ZoomFFT in float64 within 1e-5 of each maximum."""
    processor = Processor(wavelength_nm, config)
    rng = np.random.default_rng(3)
    opds = rng.uniform(0.05e6, 6.5e6, size=20)
    lines = interferogram(k_pixel, opds, pedestal=600, dc=200, flat=False)
    lines += rng.normal(0, 5, size=lines.shape)
    spectra = processor.spectra(lines)
    reference = zoom_fft_reference(processor, lines)
    error = np.abs(spectra - reference) / reference.max(axis=-1, keepdims=True)
    assert error.max() <= 1e-5


# Recovered OPD --------------------------------------------------------------


@pytest.mark.parametrize("dtype", [np.float64, np.uint16])
def test_recovers_the_opd_on_the_real_axis(
    default_processor: Processor, k_pixel: np.ndarray, dtype: type
) -> None:
    """cos(k·OPD) on the real axis: error ≤ step/2 from 50 µm to 6.5 mm."""
    opds = np.concatenate([[50e3, 100e3, 300e3], np.linspace(0.5e6, 6.5e6, 37)])
    lines = interferogram(k_pixel, opds, pedestal=1000, dtype=dtype)
    background = BackgroundReference.from_lines(
        np.full((1, k_pixel.size), 1000.0), settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    processor = Processor(
        default_processor.axis.wavelength_nm,
        ProcessingConfig(background_mode="reference"),
        background,
    )
    peaks = processor.peaks_from_lines(lines)
    step = processor.resolved.opd_step_nm
    assert np.abs(peaks.opd_nm - opds).max() <= step / 2
    # A cosine of amplitude A on a flat spectrum peaks at about A/2 counts
    # (attenuated at high OPD by the linear interpolation, A3).
    assert peaks.amplitude[:3] == pytest.approx(150, rel=0.05)
    assert (peaks.amplitude > 150 * 10 ** (-5.5 / 20)).all()


@pytest.mark.parametrize(
    ("mode", "max_error_bins"),
    [("none", 0.6), ("reference", 0.6), ("frame_mean", 0.7)],
)
def test_recovers_the_opd_of_the_simulator(
    wavelength_nm: np.ndarray, mode: str, max_error_bins: float
) -> None:
    """Cross test with SimulationModel: the peak follows its true OPD.

    The simulator has a Gaussian source on a pedestal, so the peak is wider
    than with the flat spectra above; the error stays near half a bin.
    """
    model = SimulationModel()
    times_s = 100.0 + np.arange(1000) * 3.7e-3  # 250–350 µm of OPD
    lines = model.counts(times_s, rng=np.random.default_rng(3))
    dark = SimulationModel(visibility=0.0, noise_counts=0.0).counts(times_s[:10])
    background = BackgroundReference.from_lines(
        dark, settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    processor = Processor(
        wavelength_nm, ProcessingConfig(background_mode=mode), background
    )
    peaks = processor.peaks_from_lines(lines)
    error_bins = (peaks.opd_nm - model.opd_nm(times_s)) / processor.resolved.opd_step_nm
    assert np.abs(error_bins).max() <= max_error_bins


def test_recovers_the_opd_with_a_fine_step(
    wavelength_nm: np.ndarray, k_pixel: np.ndarray
) -> None:
    """With 100 nm per bin the error stays ≤ step/2."""
    processor = Processor(
        wavelength_nm, ProcessingConfig.with_opd_step(100.0, 1.2e6, 3.0e6)
    )
    opds = np.linspace(1.25e6, 2.95e6, 23)
    peaks = processor.peaks(processor.spectra(interferogram(k_pixel, opds)))
    assert np.abs(peaks.opd_nm - opds).max() <= processor.resolved.opd_step_nm / 2


def test_peak_on_the_edge_is_kept(
    wavelength_nm: np.ndarray, k_pixel: np.ndarray
) -> None:
    """E5: a reflector just above the band peaks on the last bin."""
    # E5: the reflector is above the band, so the maximum is the last bin.
    processor = Processor(
        wavelength_nm, ProcessingConfig(min_opd_nm=1e6, max_opd_nm=2e6)
    )
    peaks = processor.peaks_from_lines(interferogram(k_pixel, 2.003e6))
    assert peaks.index[0] == processor.length_opd - 1
    assert peaks.opd_nm[0] == processor.opd_nm[-1]


# Background subtraction -----------------------------------------------------


def test_reference_removes_a_shaped_pedestal(
    wavelength_nm: np.ndarray, k_pixel: np.ndarray
) -> None:
    """'reference' removes a shaped pedestal that otherwise wins at the edge."""
    opd = 400e3
    lines = interferogram(
        k_pixel,
        np.full(100, opd),
        amplitude=40,
        pedestal=600,
        dc=300,
        flat=False,
        dtype=np.uint16,
    )
    dark = interferogram(
        k_pixel, np.zeros(50), amplitude=0, pedestal=600, dc=300, flat=False
    )
    without = Processor(wavelength_nm).peaks_from_lines(lines)
    # Without background the DC skirt wins: the peak is on the lower edge.
    assert (without.index == 0).all()

    background = BackgroundReference.from_lines(
        dark, settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    processor = Processor(
        wavelength_nm, ProcessingConfig(background_mode="reference"), background
    )
    processed = processor.process(make_frame(lines))
    step = processor.resolved.opd_step_nm
    assert np.abs(processed.peak_opd_nm - opd).max() <= step / 2
    assert not processed.background_stale


def test_reference_equals_subtracting_before_resampling(
    wavelength_nm: np.ndarray, k_pixel: np.ndarray
) -> None:
    """Subtracting after resampling equals subtracting before (linearity)."""
    rng = np.random.default_rng(4)
    lines = interferogram(k_pixel, rng.uniform(1e5, 6e6, 30), pedestal=600, dc=300)
    counts = interferogram(k_pixel, 0.0, amplitude=0, pedestal=590, dc=310, flat=False)[
        0
    ]
    background = BackgroundReference(
        counts=counts,
        n_lines=1,
        settings=DEFAULT_SETTINGS,
        camera_id="sim",
        captured_at="2026-12-01T00:00:00+00:00",
    )
    with_reference = Processor(
        wavelength_nm, ProcessingConfig(background_mode="reference"), background
    )
    plain = Processor(wavelength_nm)
    np.testing.assert_allclose(
        with_reference.resample(lines), plain.resample(lines - counts), atol=1e-9
    )
    np.testing.assert_allclose(
        with_reference.spectra(lines), plain.spectra(lines - counts), rtol=0, atol=1e-3
    )


def test_background_stale_w3(wavelength_nm: np.ndarray, k_pixel: np.ndarray) -> None:
    """W3: background_stale flags other settings, and the subtraction still applies."""
    background = BackgroundReference.from_lines(
        np.full((2, k_pixel.size), 600.0), settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    processor = Processor(
        wavelength_nm, ProcessingConfig(background_mode="reference"), background
    )
    lines = interferogram(k_pixel, np.full(100, 1e6), pedestal=600, dtype=np.uint16)
    fresh = processor.process(make_frame(lines, DEFAULT_SETTINGS))
    stale = processor.process(make_frame(lines, OTHER_SETTINGS))
    assert not fresh.background_stale
    assert stale.background_stale
    # The subtraction is applied anyway.
    np.testing.assert_array_equal(stale.spectra, fresh.spectra)
    # Other modes never mark it, even with a background passed.
    none = Processor(wavelength_nm, ProcessingConfig(), background)
    assert not none.process(make_frame(lines, OTHER_SETTINGS)).background_stale


def manual_frame_mean(lines: np.ndarray) -> np.ndarray:
    """Subtract the window means of A5 in pixel space, along axis -2."""
    out = lines.astype(np.float64)
    n_lines = out.shape[-2]
    n_windows = n_lines // FRAME_MEAN_LINES
    if n_windows == 0:
        return out - out.mean(axis=-2, keepdims=True)
    last_mean = None
    for w in range(n_windows):
        window = slice(w * FRAME_MEAN_LINES, (w + 1) * FRAME_MEAN_LINES)
        last_mean = out[..., window, :].mean(axis=-2, keepdims=True)
        out[..., window, :] -= last_mean
    out[..., n_windows * FRAME_MEAN_LINES :, :] -= last_mean
    return out


@pytest.fixture(scope="module")
def oscillating_lines(k_pixel: np.ndarray) -> np.ndarray:
    """350 lines with an oscillating OPD on a shaped background, uint16."""
    t = np.arange(350)
    opd = 1.5e6 + 0.4e6 * np.sin(2 * np.pi * t / 37)
    return interferogram(
        k_pixel, opd, amplitude=60, pedestal=600, dc=250, flat=False, dtype=np.uint16
    )


@pytest.mark.parametrize("n_lines", [350, 300, 100, 99, 40, 1])
def test_frame_mean_windows_and_remainder(
    wavelength_nm: np.ndarray, oscillating_lines: np.ndarray, n_lines: int
) -> None:
    """'frame_mean' uses windows of 100 lines and the remainder rule of A5."""
    lines = oscillating_lines[:n_lines]
    frame_mean = Processor(
        wavelength_nm, ProcessingConfig(background_mode="frame_mean")
    )
    plain = Processor(wavelength_nm)
    expected = plain.resample(manual_frame_mean(lines))
    np.testing.assert_allclose(frame_mean.resample(lines), expected, atol=1e-8)
    np.testing.assert_allclose(
        frame_mean.spectra(lines),
        plain.spectra(manual_frame_mean(lines)),
        rtol=0,
        atol=1e-4,
    )


def test_frame_mean_does_not_depend_on_chunk_lines(
    wavelength_nm: np.ndarray, oscillating_lines: np.ndarray
) -> None:
    """'frame_mean' gives the same result for any chunk_lines."""
    processor = Processor(wavelength_nm, ProcessingConfig(background_mode="frame_mean"))
    reference = processor.spectra(oscillating_lines, chunk_lines=10_000)
    reference_peaks = processor.peaks(reference)
    for chunk_lines in (1, 99, 100, 150, 200, 250, 1024):
        spectra = processor.spectra(oscillating_lines, chunk_lines=chunk_lines)
        np.testing.assert_allclose(spectra, reference, rtol=1e-6, atol=1e-6)
        peaks = processor.peaks_from_lines(oscillating_lines, chunk_lines=chunk_lines)
        np.testing.assert_array_equal(peaks.index, reference_peaks.index)
    # The oscillating mirror is found in every line, despite the background.
    t = np.arange(350)
    opd = 1.5e6 + 0.4e6 * np.sin(2 * np.pi * t / 37)
    step = processor.resolved.opd_step_nm
    # The window mean keeps a little of the fringes: allow one step.
    assert np.abs(reference_peaks.opd_nm - opd).max() <= step


def test_frame_mean_windows_follow_axis_minus_2(
    wavelength_nm: np.ndarray, oscillating_lines: np.ndarray
) -> None:
    """Windows run along axis -2, separately for each leading index."""
    processor = Processor(wavelength_nm, ProcessingConfig(background_mode="frame_mean"))
    stacked = np.stack([oscillating_lines[:250], oscillating_lines[100:]])
    spectra = processor.spectra(stacked, chunk_lines=100)
    for i in range(2):
        np.testing.assert_allclose(
            spectra[i], processor.spectra(stacked[i]), rtol=1e-6, atol=1e-6
        )


def test_frame_mean_ignores_non_finite_lines(
    wavelength_nm: np.ndarray, oscillating_lines: np.ndarray
) -> None:
    """A non-finite line is NaN and does not spoil its window mean."""
    processor = Processor(wavelength_nm, ProcessingConfig(background_mode="frame_mean"))
    lines = oscillating_lines[:100].astype(np.float64)
    lines[7, 50] = np.nan
    spectra = processor.spectra(lines)
    assert np.isnan(spectra[7]).all()
    others = np.delete(lines, 7, axis=0)
    expected = Processor(wavelength_nm).spectra(others - others.mean(axis=0))
    np.testing.assert_allclose(np.delete(spectra, 7, axis=0), expected, atol=1e-4)


# Consistency between methods ------------------------------------------------


def test_peaks_from_lines_equals_peaks_of_spectra(
    default_processor: Processor, k_pixel: np.ndarray
) -> None:
    """peaks_from_lines(x) equals peaks(spectra(x)) for any chunk_lines."""
    rng = np.random.default_rng(5)
    lines = interferogram(k_pixel, rng.uniform(1e5, 6e6, 2500), pedestal=0)
    expected = default_processor.peaks(default_processor.spectra(lines))
    for chunk_lines in (1, 333, 1024, 5000):
        peaks = default_processor.peaks_from_lines(lines, chunk_lines=chunk_lines)
        np.testing.assert_array_equal(peaks.index, expected.index)
        np.testing.assert_array_equal(peaks.opd_nm, expected.opd_nm)
        np.testing.assert_allclose(peaks.amplitude, expected.amplitude, rtol=1e-6)


def test_process_equals_spectra_and_peaks(
    default_processor: Processor, k_pixel: np.ndarray
) -> None:
    """process(frame) is exactly peaks(spectra(frame.lines))."""
    lines = interferogram(
        k_pixel, np.linspace(1e6, 2e6, 100), pedestal=600, dtype=np.uint16
    )
    frame = make_frame(lines)
    processed = default_processor.process(frame)
    assert isinstance(processed, ProcessedFrame)
    assert processed.frame is frame
    assert processed.resolved is default_processor.resolved
    assert processed.opd_nm is default_processor.resolved.opd_nm
    spectra = default_processor.spectra(frame.lines)
    np.testing.assert_array_equal(processed.spectra, spectra)
    peaks = default_processor.peaks(spectra)
    np.testing.assert_array_equal(processed.peak_opd_nm, peaks.opd_nm)
    np.testing.assert_array_equal(processed.peak_amplitude, peaks.amplitude)
    np.testing.assert_array_equal(processed.peak_index, peaks.index)
    assert processed.spectra.shape == (100, 2048)
    assert processed.spectra.dtype == np.float64
    assert processed.peak_index.dtype == np.intp
    for array in (
        processed.spectra,
        processed.peak_opd_nm,
        processed.peak_amplitude,
        processed.peak_index,
    ):
        assert not array.flags.writeable


def test_order_of_lines_is_kept(
    default_processor: Processor, k_pixel: np.ndarray
) -> None:
    """Lines keep their order."""
    opds = np.linspace(1e6, 5e6, 50)
    peaks = default_processor.peaks_from_lines(interferogram(k_pixel, opds))
    reversed_peaks = default_processor.peaks_from_lines(
        interferogram(k_pixel, opds[::-1])
    )
    np.testing.assert_array_equal(peaks.index, reversed_peaks.index[::-1])


def test_threads_share_a_processor(
    default_processor: Processor, k_pixel: np.ndarray
) -> None:
    """Several threads can use the same Processor at once."""
    frame = make_frame(
        interferogram(
            k_pixel, np.linspace(1e6, 2e6, 100), pedestal=600, dtype=np.uint16
        )
    )
    expected = default_processor.process(frame).spectra
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: default_processor.process(frame), range(16)))
    for result in results:
        np.testing.assert_array_equal(result.spectra, expected)


# Shapes ---------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["none", "frame_mean"])
def test_arbitrary_leading_dimensions(
    wavelength_nm: np.ndarray, k_pixel: np.ndarray, mode: str
) -> None:
    """Arbitrary leading dimensions give the same result as each slice."""
    processor = Processor(wavelength_nm, ProcessingConfig(background_mode=mode))
    rng = np.random.default_rng(6)
    opds = rng.uniform(1e5, 6e6, size=(2, 3, 120))
    lines = interferogram(k_pixel, opds.ravel(), pedestal=600, dtype=np.uint16)
    lines = lines.reshape(2, 3, 120, -1)
    spectra = processor.spectra(lines, chunk_lines=200)
    assert spectra.shape == (2, 3, 120, processor.length_opd)
    peaks = processor.peaks_from_lines(lines)
    assert (
        peaks.opd_nm.shape == peaks.index.shape == peaks.amplitude.shape == (2, 3, 120)
    )
    assert processor.resample(lines).shape == (2, 3, 120, processor.axis.n_k)
    for i, j in np.ndindex(2, 3):
        np.testing.assert_allclose(
            spectra[i, j], processor.spectra(lines[i, j]), rtol=1e-6, atol=1e-6
        )
    np.testing.assert_array_equal(peaks.index, processor.peaks(spectra).index)


def test_single_line(default_processor: Processor, k_pixel: np.ndarray) -> None:
    """A 1-D line gives a 1-D transform and scalar-shaped peaks."""
    line = interferogram(k_pixel, 2e6)[0]
    spectra = default_processor.spectra(line)
    assert spectra.shape == (default_processor.length_opd,)
    peaks = default_processor.peaks(spectra)
    assert isinstance(peaks, Peaks)
    assert peaks.opd_nm.shape == ()
    assert abs(float(peaks.opd_nm) - 2e6) <= default_processor.resolved.opd_step_nm / 2
    assert default_processor.peaks_from_lines(line).index == peaks.index


@pytest.mark.parametrize("dtype", [np.uint16, np.int32, np.float32, np.float64])
def test_input_dtypes(
    default_processor: Processor, k_pixel: np.ndarray, dtype: type
) -> None:
    """Integer and float inputs give the same transform."""
    lines = interferogram(k_pixel, [1e6, 3e6], pedestal=600, dtype=np.uint16)
    reference = default_processor.spectra(lines)
    np.testing.assert_allclose(
        default_processor.spectra(lines.astype(dtype)), reference, rtol=1e-5, atol=1e-4
    )


def test_e4_frame_without_lines(default_processor: Processor) -> None:
    """E4: a frame without lines gives arrays of zero rows."""
    frame = make_frame(np.zeros((0, 2048), dtype=np.uint16))
    processed = default_processor.process(frame)
    assert processed.spectra.shape == (0, default_processor.length_opd)
    assert processed.peak_opd_nm.shape == (0,)
    assert processed.peak_index.shape == (0,)
    frame_mean = Processor(
        default_processor.axis.wavelength_nm,
        ProcessingConfig(background_mode="frame_mean"),
    )
    assert frame_mean.process(frame).spectra.shape == (0, frame_mean.length_opd)
    assert default_processor.peaks_from_lines(np.zeros((3, 0, 2048))).index.shape == (
        3,
        0,
    )


def test_e3_non_finite_lines(default_processor: Processor, k_pixel: np.ndarray) -> None:
    """E3: lines with NaN or inf give NaN rows and NaN peaks."""
    lines = interferogram(k_pixel, [1e6, 2e6, 3e6, 4e6])
    lines[1, 10] = np.nan
    lines[2, 2000] = np.inf
    spectra = default_processor.spectra(lines)
    assert np.isnan(spectra[1]).all()
    assert np.isnan(spectra[2]).all()
    assert np.isfinite(spectra[[0, 3]]).all()
    peaks = default_processor.peaks(spectra)
    assert np.isnan(peaks.opd_nm[[1, 2]]).all()
    assert np.isnan(peaks.amplitude[[1, 2]]).all()
    assert np.isfinite(peaks.opd_nm[[0, 3]]).all()
    from_lines = default_processor.peaks_from_lines(lines)
    np.testing.assert_array_equal(from_lines.opd_nm, peaks.opd_nm)


def test_outputs_are_read_only(
    default_processor: Processor, k_pixel: np.ndarray
) -> None:
    """Every array returned is read-only."""
    lines = interferogram(k_pixel, [1e6])
    for array in (
        default_processor.spectra(lines),
        default_processor.resample(lines),
        *default_processor.peaks_from_lines(lines),
        default_processor.opd_nm,
    ):
        assert not array.flags.writeable


# Errors ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(np.zeros((10, 2047)), id="pixels"),
        pytest.param(np.zeros((2048, 10)), id="transposed"),
        pytest.param(np.float64(1.0), id="scalar"),
        pytest.param(np.zeros((2, 2048), dtype=complex), id="complex"),
        pytest.param(np.zeros((2, 2048), dtype=bool), id="bool"),
        pytest.param(np.array([["x"] * 2048]), id="text"),
        pytest.param([[1, 2], [3]], id="ragged"),
    ],
)
def test_e2_invalid_lines(default_processor: Processor, lines: object) -> None:
    """E2: wrong pixel count or a non-real array raise."""
    for call in (
        default_processor.spectra,
        default_processor.peaks_from_lines,
        default_processor.resample,
    ):
        with pytest.raises(ProcessingInputError):
            call(lines)


def test_e2_process_with_another_pixel_count(default_processor: Processor) -> None:
    """E2 also applies to process()."""
    with pytest.raises(ProcessingInputError):
        default_processor.process(make_frame(np.zeros((100, 1024), dtype=np.uint16)))


@pytest.mark.parametrize("chunk_lines", [0, -5, 1.5, True, None])
def test_invalid_chunk_lines(default_processor: Processor, chunk_lines: object) -> None:
    """chunk_lines must be an integer ≥ 1."""
    lines = np.zeros((2, 2048))
    with pytest.raises(ProcessingInputError):
        default_processor.spectra(lines, chunk_lines=chunk_lines)  # type: ignore[arg-type]
    with pytest.raises(ProcessingInputError):
        default_processor.peaks_from_lines(lines, chunk_lines=chunk_lines)  # type: ignore[arg-type]


def test_peaks_checks_the_length(default_processor: Processor) -> None:
    """peaks() checks the bin count and the dtype."""
    with pytest.raises(ProcessingInputError):
        default_processor.peaks(np.zeros((3, 100)))
    with pytest.raises(ProcessingInputError):
        default_processor.peaks(np.zeros((3, 2048), dtype=complex))


def test_e1_from_the_constructor() -> None:
    """E1 propagates from the constructor."""
    with pytest.raises(ProcessingInputError):
        Processor([800.0, 799.0])


def test_c5_c6_from_the_constructor(wavelength_nm: np.ndarray) -> None:
    """C5 and C6 propagate from the constructor."""
    with pytest.raises(ProcessingConfigError) as info:
        Processor(wavelength_nm, ProcessingConfig(max_opd_nm=7e6))
    assert info.value.field == "max_opd_nm"
    with pytest.raises(ProcessingConfigError) as info:
        Processor(wavelength_nm, ProcessingConfig(min_opd_nm=1e6, max_opd_nm=1.005e6))
    assert info.value.field == "min_opd_nm"


def test_c9_reference_without_background(wavelength_nm: np.ndarray) -> None:
    """C9: 'reference' needs a background of n_pixels values."""
    config = ProcessingConfig(background_mode="reference")
    with pytest.raises(ProcessingConfigError, match="fondo de referencia") as info:
        Processor(wavelength_nm, config)
    assert info.value.field == "background_mode"
    short = BackgroundReference.from_lines(
        np.ones((2, 1024)), settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    with pytest.raises(ProcessingConfigError) as info:
        Processor(wavelength_nm, config, short)
    assert info.value.field == "background_mode"


def test_attributes(wavelength_nm: np.ndarray) -> None:
    """Read-only attributes of the Processor."""
    config = ProcessingConfig(length_opd=4096)
    processor = Processor(wavelength_nm, config)
    assert processor.config is config
    assert processor.background is None
    assert processor.n_pixels == 2048
    assert processor.length_opd == 4096
    assert processor.opd_nm is processor.resolved.opd_nm
    np.testing.assert_array_equal(processor.axis.wavelength_nm, wavelength_nm)

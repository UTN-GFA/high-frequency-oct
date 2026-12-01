"""Synthetic data for the processing tests: real λ axis, interferograms, frames."""

import numpy as np

from hfoct.spectrometer import DEFAULT_SETTINGS, Frame, SensorSettings

N_PIXELS = 2048
# Current calibration of the Cobra SRC (src/WasatchAPI.py), increasing powers
# of the pixel index: 794.22 to 877.97 nm.
CALIBRATION_NM = (7.94223e2, 4.62979e-2, -2.60004e-6, -1.48385e-11)


def calibration_wavelength_nm(n_pixels: int = N_PIXELS) -> np.ndarray:
    """Wavelength of each pixel with the current calibration."""
    return np.polynomial.polynomial.polyval(np.arange(n_pixels), CALIBRATION_NM)


def source_envelope(k_pixel: np.ndarray) -> np.ndarray:
    """Gaussian source spectrum on the pixels, peak 1, like the simulator."""
    center = k_pixel.mean()
    width = 0.3 * (k_pixel.max() - k_pixel.min())
    return np.exp(-(((k_pixel - center) / width) ** 2))


def interferogram(  # noqa: PLR0913
    k_pixel: np.ndarray,
    opd_nm: float | np.ndarray,
    *,
    amplitude: float = 300.0,
    pedestal: float = 0.0,
    dc: float = 0.0,
    flat: bool = True,
    dtype: type = np.float64,
) -> np.ndarray:
    """Lines ``P + S(k)·(D + A·cos(k·OPD))``, one per OPD.

    Args:
        k_pixel: ``2π/λ`` of each pixel.
        opd_nm: OPD of each line (scalar or 1-D).
        amplitude: Fringe amplitude ``A`` in counts.
        pedestal: Constant ``P`` in counts.
        dc: Non-interferometric level ``D`` in counts, shaped by ``S(k)``.
        flat: If true, ``S(k) = 1``; otherwise the Gaussian envelope.
        dtype: Output dtype; ``uint16`` rounds.

    Returns:
        ``(n_opd, n_pixels)``.

    """
    opd = np.atleast_1d(np.asarray(opd_nm, dtype=np.float64))
    envelope = np.ones_like(k_pixel) if flat else source_envelope(k_pixel)
    lines = pedestal + envelope * (dc + amplitude * np.cos(np.outer(opd, k_pixel)))
    if np.dtype(dtype) == np.uint16:
        return np.ascontiguousarray(np.rint(lines).astype(np.uint16))
    return lines.astype(dtype)


def make_frame(lines: np.ndarray, settings: SensorSettings = DEFAULT_SETTINGS) -> Frame:
    """Wrap lines, converted to uint16, in a ``Frame``."""
    counts = np.ascontiguousarray(lines, dtype=np.uint16)
    return Frame(
        lines=counts,
        line_times_s=np.arange(counts.shape[0], dtype=np.float64) * 1e-4,
        settings=settings,
        lost_lines=0,
        sequence=0,
    )

"""What the worker emits each cycle: the processed frame plus what the plots need.

Means, edge peaks and timing are computed in the worker thread, so the
interface thread only draws.
"""

from dataclasses import dataclass

import numpy as np

from hfoct.processing import ProcessedFrame, ResolvedConfig
from hfoct.spectrometer import Frame


@dataclass(frozen=True)
class FrameTiming:
    """Instants of one cycle, in ``time.perf_counter()`` seconds.

    Attributes:
        due_s: When the cycle started (its turn, or later if it was late).
        read_start_s: Start of the read.
        read_end_s: The block arrived.
        processed_s: ``processor.process()`` finished.

    """

    due_s: float
    read_start_s: float
    read_end_s: float
    processed_s: float


@dataclass(frozen=True)
class EdgeSummary:
    """Peaks on the edges of the band in one frame (E5 of Processing).

    Attributes:
        lower: Lines with the peak at index 0.
        upper: Lines with the peak at index ``length_opd − 1``.
        valid: Lines with a finite peak.

    """

    lower: int
    upper: int
    valid: int

    @classmethod
    def of(cls, processed: ProcessedFrame) -> "EdgeSummary":
        """Count the edge peaks of a processed frame.

        Args:
            processed: Output of ``Processor.process()``.

        Returns:
            The summary.

        """
        index = processed.peak_index
        valid = np.isfinite(processed.peak_opd_nm)
        last = processed.resolved.length_opd - 1
        return cls(
            lower=int(np.count_nonzero(valid & (index == 0))),
            upper=int(np.count_nonzero(valid & (index == last))),
            valid=int(np.count_nonzero(valid)),
        )


@dataclass(frozen=True, eq=False)
class LiveFrame:
    """One cycle of the live view, ready to draw. Arrays are read-only.

    Attributes:
        processed: Output of ``processor.process(frame)``.
        wavelength_nm: ``processor.axis.wavelength_nm`` of the processor
            used, without a copy.
        mean_counts: Mean of ``frame.lines`` over the lines,
            ``(n_pixels,)`` ``float64``; ``NaN`` without lines.
        mean_spectrum: Mean of ``spectra`` over the lines,
            ``(length_opd,)`` ``float64``; ``NaN`` without lines.
        mean_peak_index: ``argmax(mean_spectrum)``; ``-1`` if it has no
            finite value.
        edges: Edge peaks of the frame.
        skipped_lines: Lines discarded by ``read_latest()`` since the previous
            cycle.
        timing: Instants of the cycle.

    """

    processed: ProcessedFrame
    wavelength_nm: np.ndarray
    mean_counts: np.ndarray
    mean_spectrum: np.ndarray
    mean_peak_index: int
    edges: EdgeSummary
    skipped_lines: int
    timing: FrameTiming

    def __post_init__(self) -> None:
        """Make the computed arrays read-only."""
        self.mean_counts.flags.writeable = False
        self.mean_spectrum.flags.writeable = False

    @property
    def frame(self) -> Frame:
        """The raw frame."""
        return self.processed.frame

    @property
    def resolved(self) -> ResolvedConfig:
        """Configuration the frame was computed with; compare with ``is``."""
        return self.processed.resolved

    @property
    def n_lines(self) -> int:
        """Lines of the frame."""
        return self.processed.frame.n_lines


def make_live_frame(
    processed: ProcessedFrame,
    wavelength_nm: np.ndarray,
    *,
    skipped_lines: int,
    timing: FrameTiming,
) -> LiveFrame:
    """Compute the means and the edge summary of a processed frame.

    Args:
        processed: Output of ``processor.process(frame)``.
        wavelength_nm: λ axis of that processor.
        skipped_lines: Lines discarded since the previous cycle.
        timing: Instants of the cycle.

    Returns:
        The frame for the plots.

    """
    lines = processed.frame.lines
    spectra = processed.spectra
    if lines.shape[0]:
        mean_counts = lines.mean(axis=0, dtype=np.float64)
        mean_spectrum = spectra.mean(axis=0, dtype=np.float64)
    else:
        mean_counts = np.full(lines.shape[1], np.nan)
        mean_spectrum = np.full(spectra.shape[-1], np.nan)
    finite = np.isfinite(mean_spectrum)
    if finite.any():
        mean_peak_index = int(np.argmax(np.where(finite, mean_spectrum, -np.inf)))
    else:
        mean_peak_index = -1
    return LiveFrame(
        processed=processed,
        wavelength_nm=wavelength_nm,
        mean_counts=mean_counts,
        mean_spectrum=mean_spectrum,
        mean_peak_index=mean_peak_index,
        edges=EdgeSummary.of(processed),
        skipped_lines=int(skipped_lines),
        timing=timing,
    )

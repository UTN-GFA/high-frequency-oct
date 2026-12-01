"""Processing: from raw spectra to the transformed signal and its peaks.

Other modules and the notebooks import only what is re-exported here. F3a adds
``ProcessingSession``.
"""

from hfoct.processing.axis import SpectralAxis
from hfoct.processing.background import BackgroundReference
from hfoct.processing.config import MAX_LENGTH_OPD, ProcessingConfig, ResolvedConfig
from hfoct.processing.errors import (
    ProcessingConfigError,
    ProcessingError,
    ProcessingInputError,
)
from hfoct.processing.processor import (
    FRAME_MEAN_LINES,
    PROCESSING_VERSION,
    Peaks,
    ProcessedFrame,
    Processor,
)

__all__ = [
    "FRAME_MEAN_LINES",
    "MAX_LENGTH_OPD",
    "PROCESSING_VERSION",
    "BackgroundReference",
    "Peaks",
    "ProcessedFrame",
    "ProcessingConfig",
    "ProcessingConfigError",
    "ProcessingError",
    "ProcessingInputError",
    "Processor",
    "ResolvedConfig",
    "SpectralAxis",
]

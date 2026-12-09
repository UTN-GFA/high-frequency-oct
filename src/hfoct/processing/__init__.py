"""Processing: from raw spectra to the transformed signal and its peaks.

Other modules and the notebooks import only what is re-exported here.
``ProcessingSession`` is imported on first access (PEP 562), so importing the
package does not import Qt.
"""

from typing import TYPE_CHECKING, Any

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

if TYPE_CHECKING:
    from hfoct.processing.session import ProcessingSession


def __getattr__(name: str) -> Any:  # noqa: ANN401
    """Import ``ProcessingSession`` (Qt) on first access.

    Raises:
        AttributeError: If ``name`` is not part of the package.

    """
    if name != "ProcessingSession":
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)
    from hfoct.processing.session import ProcessingSession  # noqa: PLC0415

    globals()[name] = ProcessingSession
    return ProcessingSession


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
    "ProcessingSession",
    "Processor",
    "ResolvedConfig",
    "SpectralAxis",
]

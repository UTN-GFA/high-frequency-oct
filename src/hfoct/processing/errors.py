"""Exceptions of the processing module.

All derive from :class:`ProcessingError`. Messages are in Spanish because the
sessions show them to the user.
"""

from hfoct.errors import HfoctError


class ProcessingError(HfoctError):
    """Base class of every processing error."""


class ProcessingConfigError(ProcessingError, ValueError):
    """A processing configuration is invalid (C1–C9).

    Attributes:
        field: Name of the offending ``ProcessingConfig`` field, in English, so
            the view can mark its control.

    """

    def __init__(self, message: str, *, field: str) -> None:
        """Build the error.

        Args:
            message: Spanish message for the user.
            field: Name of the offending configuration field.

        """
        self.field = field
        super().__init__(message)


class ProcessingInputError(ProcessingError, ValueError):
    """An input array or wavelength axis is unusable (E1, E2, E7)."""

"""Exceptions of the live view.

Messages are in Spanish because the interface shows them as they are.
"""

from hfoct.errors import HfoctError


class LiveViewError(HfoctError):
    """Base class of every live view error, and invalid actions for the state."""


class LiveViewConfigError(LiveViewError, ValueError):
    """Invalid configuration of the live view or of a plot.

    Attributes:
        field: Name of the offending field, so the interface can mark it.

    """

    def __init__(self, message: str, *, field: str) -> None:
        """Create the error.

        Args:
            message: Explanation for the user, in Spanish.
            field: Name of the offending field.

        """
        super().__init__(message)
        self.field = field

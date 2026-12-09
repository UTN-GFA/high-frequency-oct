"""Exceptions and plan issues of the acquisition module.

All exceptions derive from :class:`MeasurementError`. When wrapping another
error, raise with ``raise ... from error`` so the cause is kept. Messages are
in Spanish because the session shows them to the user.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from hfoct.errors import HfoctError

Severity = Literal["error", "warning"]
CONFIG_CODE = "CFG"
"""Code of a :class:`PlanIssue` raised by a field of the configuration itself."""


@dataclass(frozen=True)
class PlanIssue:
    """A problem found while validating a configuration or a plan.

    Attributes:
        code: ``"V1"`` to ``"V20"`` (see the SDS), or ``"CFG"`` for a field of
            the configuration out of its range.
        severity: ``"error"`` (prevents the measurement) or ``"warning"``.
        message: Explanation in Spanish.
        takes: Indices of the affected takes (execution order); empty when the
            issue concerns the whole plan.
        field: Configuration field the issue refers to, so the view can mark
            its control; ``None`` if it is not tied to one field.

    """

    code: str
    severity: Severity
    message: str
    takes: tuple[int, ...] = ()
    field: str | None = None

    @property
    def is_error(self) -> bool:
        """Whether the issue prevents the measurement."""
        return self.severity == "error"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary.

        Returns:
            The fields, with ``takes`` as a list.

        """
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "takes": list(self.takes),
            "field": self.field,
        }

    def __str__(self) -> str:
        """Return ``"V2: message"``."""
        return f"{self.code}: {self.message}"


class MeasurementError(HfoctError):
    """Base class of every acquisition error."""


class MeasurementConfigError(MeasurementError, ValueError):
    """A measurement configuration or its plan is invalid.

    Attributes:
        issues: The issues that make it invalid, to mark the controls.

    """

    def __init__(self, message: str, issues: Iterable[PlanIssue] = ()) -> None:
        """Build the error.

        Args:
            message: Spanish message for the user.
            issues: The issues found.

        """
        self.issues: tuple[PlanIssue, ...] = tuple(issues)
        super().__init__(message)


class MeasurementSetupError(MeasurementError):
    """The measurement could not start; no folder was created.

    Attributes:
        issues: Plan issues that prevented it, if that was the cause.

    """

    def __init__(self, message: str, issues: Iterable[PlanIssue] = ()) -> None:
        """Build the error.

        Args:
            message: Spanish message for the user.
            issues: Plan issues that prevented the start.

        """
        self.issues: tuple[PlanIssue, ...] = tuple(issues)
        super().__init__(message)


class StorageError(MeasurementError, OSError):
    """The measurement folder or one of its files could not be written."""


class PresetError(MeasurementError, ValueError):
    """A preset file is unreadable, of another version, or invalid."""


class MeasurementFormatError(MeasurementError, ValueError):
    """A saved measurement has an unknown format version or missing files."""

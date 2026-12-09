"""Exceptions of the spectrometer module.

All derive from :class:`SpectrometerError`. When wrapping another error, raise
with ``raise ... from error`` so the cause is kept. Messages are in Spanish
because the sessions show them to the user.
"""

from collections.abc import Iterable

from hfoct.errors import HfoctError


class SpectrometerError(HfoctError):
    """Base class of every spectrometer error."""


class NotConnectedError(SpectrometerError):
    """A reservation was requested while no spectrometer is connected."""


class SpectrometerBusyError(SpectrometerError):
    """The owner is not preemptible, or another request is already pending."""


class ReservationTimeoutError(SpectrometerBusyError):
    """The preemption of the current owner did not finish in time."""


class ReservationError(SpectrometerError):
    """Misuse of a reservation.

    For example: used after release, changing settings without
    ``lock_settings``, or opening a second stream.
    """


class PreemptedError(SpectrometerError):
    """A read was attempted on a reservation that has been preempted."""


class InvalidSettingsError(SpectrometerError, ValueError):
    """Sensor settings violate the limits of algorithm A1.

    Attributes:
        violations: Every rule that failed, in Spanish, to show them together.

    """

    def __init__(self, violations: Iterable[str]) -> None:
        """Build the error from the list of violated rules.

        Args:
            violations: One Spanish sentence per violated rule.

        """
        self.violations: tuple[str, ...] = tuple(violations)
        super().__init__("Parámetros inválidos: " + "; ".join(self.violations))


class SettingsLockedError(SpectrometerError):
    """The panel requested a change while settings are locked by the owner."""


class ReadTimeoutError(SpectrometerError):
    """No block arrived within ``frame_timeout_s``."""


class ReadCancelledError(SpectrometerError):
    """The read was cancelled through its ``cancel`` event."""


class LinesLostError(SpectrometerError):
    """Lines were overwritten in the ring while reading with ``allow_loss=False``.

    Attributes:
        lost_lines: Number of lines lost.

    """

    def __init__(self, message: str, *, lost_lines: int) -> None:
        """Build the error.

        Args:
            message: Spanish message for the user.
            lost_lines: Number of lines lost.

        """
        self.lost_lines = lost_lines
        super().__init__(message)


class ReadRequestError(SpectrometerError, ValueError):
    """``n_lines`` is invalid or larger than ``max_read_lines``."""


class CommunicationError(SpectrometerError):
    """IMAQ or serial error, or the controller is in the ``FAULTED`` state."""


class CommandRejectedError(CommunicationError):
    """The camera answered ``<err>`` to a serial command.

    Attributes:
        command: The command that was rejected.

    """

    def __init__(self, message: str, *, command: str) -> None:
        """Build the error.

        Args:
            message: Spanish message for the user.
            command: The serial command that was rejected.

        """
        self.command = command
        super().__init__(message)


class CalibrationError(SpectrometerError):
    """The calibration JSON is unreadable or its wavelength axis not monotonic."""

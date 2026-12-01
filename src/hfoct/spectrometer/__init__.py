"""Spectrometer: connect the Cobra 2048, apply settings, read frames, arbitrate.

Other modules import only what is re-exported here. F1a adds the controller,
the session, the drivers, the calibration and the preferences.
"""

from hfoct.spectrometer.errors import (
    CalibrationError,
    CommandRejectedError,
    CommunicationError,
    InvalidSettingsError,
    LinesLostError,
    NotConnectedError,
    PreemptedError,
    ReadCancelledError,
    ReadRequestError,
    ReadTimeoutError,
    ReservationError,
    ReservationTimeoutError,
    SettingsLockedError,
    SpectrometerBusyError,
    SpectrometerError,
)
from hfoct.spectrometer.settings import DEFAULT_SETTINGS, SensorSettings
from hfoct.spectrometer.types import Frame, SpectrometerInfo, StreamStatus

__all__ = [
    "DEFAULT_SETTINGS",
    "CalibrationError",
    "CommandRejectedError",
    "CommunicationError",
    "Frame",
    "InvalidSettingsError",
    "LinesLostError",
    "NotConnectedError",
    "PreemptedError",
    "ReadCancelledError",
    "ReadRequestError",
    "ReadTimeoutError",
    "ReservationError",
    "ReservationTimeoutError",
    "SensorSettings",
    "SettingsLockedError",
    "SpectrometerBusyError",
    "SpectrometerError",
    "SpectrometerInfo",
    "StreamStatus",
]

"""Spectrometer: connect the Cobra 2048, apply settings, read frames, arbitrate.

Other modules import only what is re-exported here. ``SpectrometerSession``
and ``SpectrometerPanel`` arrive in F3a.

Importing this package never imports pylablib: ``CobraDriver`` loads it when
it is first used.
"""

from hfoct.spectrometer.calibration import Calibration, load_calibration
from hfoct.spectrometer.cobra import CobraDriver
from hfoct.spectrometer.controller import (
    FrameStream,
    SpectrometerController,
    SpectrometerListener,
    SpectrometerReservation,
    StreamProfile,
)
from hfoct.spectrometer.driver import GrabberPort, SpectrometerDriver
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
from hfoct.spectrometer.preferences import SpectrometerPreferences
from hfoct.spectrometer.settings import DEFAULT_SETTINGS, SensorSettings
from hfoct.spectrometer.simulation import (
    Fault,
    FaultKind,
    SimulatedDriver,
    SimulationModel,
    VirtualClock,
)
from hfoct.spectrometer.types import Frame, SpectrometerInfo, StreamStatus

__all__ = [
    "DEFAULT_SETTINGS",
    "CalibrationError",
    "Calibration",
    "CobraDriver",
    "CommandRejectedError",
    "CommunicationError",
    "Fault",
    "FaultKind",
    "Frame",
    "FrameStream",
    "GrabberPort",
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
    "SimulatedDriver",
    "SimulationModel",
    "SpectrometerBusyError",
    "SpectrometerController",
    "SpectrometerDriver",
    "SpectrometerError",
    "SpectrometerInfo",
    "SpectrometerListener",
    "SpectrometerPreferences",
    "SpectrometerReservation",
    "StreamProfile",
    "StreamStatus",
    "VirtualClock",
    "load_calibration",
]

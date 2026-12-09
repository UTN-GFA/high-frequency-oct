"""Spectrometer: connect the Cobra 2048, apply settings, read frames, arbitrate.

Other modules import only what is re-exported here.

Importing this package never imports pylablib, because ``CobraDriver`` loads
it when it is first used, nor Qt: ``SpectrometerSession`` and
``SpectrometerPanel`` are imported on first access (PEP 562), so the Model and
the notebooks stay free of PySide6.
"""

from typing import TYPE_CHECKING, Any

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

if TYPE_CHECKING:
    from hfoct.spectrometer.panel import SpectrometerPanel
    from hfoct.spectrometer.session import SpectrometerSession

# Qt classes, imported on first access: name -> module.
_LAZY = {
    "SpectrometerPanel": "hfoct.spectrometer.panel",
    "SpectrometerSession": "hfoct.spectrometer.session",
}


def __getattr__(name: str) -> Any:  # noqa: ANN401
    """Import the Qt classes on first access.

    Raises:
        AttributeError: If ``name`` is not part of the package.

    """
    module = _LAZY.get(name)
    if module is None:
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)
    import importlib  # noqa: PLC0415

    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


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
    "SpectrometerPanel",
    "SpectrometerPreferences",
    "SpectrometerReservation",
    "SpectrometerSession",
    "StreamProfile",
    "StreamStatus",
    "VirtualClock",
    "load_calibration",
]

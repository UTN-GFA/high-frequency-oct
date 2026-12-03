"""Acquisition: configure, validate, run and save measurements, and load them.

Other modules, scripts and notebooks import only what is re-exported here.

Importing this package does not import Qt: ``AcquisitionSession`` and
``MeasurementView`` are imported on first access (PEP 562), so the scripts and
the notebooks stay free of PySide6.
"""

from typing import TYPE_CHECKING, Any

from hfoct.acquisition.config import (
    BackgroundOptions,
    ErrorPolicy,
    ExplicitLineTimes,
    FixedDuration,
    FixedIntegration,
    FixedLines,
    FixedPeriods,
    FractionOfLineTime,
    FrequencyGrid,
    LineTimeMinus,
    MeasurementConfig,
    SaveOptions,
)
from hfoct.acquisition.errors import (
    MeasurementConfigError,
    MeasurementError,
    MeasurementFormatError,
    MeasurementSetupError,
    PlanIssue,
    PresetError,
    StorageError,
)
from hfoct.acquisition.loading import Measurement, TakeData, load_measurement
from hfoct.acquisition.plan import (
    CostModel,
    Estimate,
    MeasurementPlan,
    PlanContext,
    SweepPoint,
    Take,
    plan_measurement,
)
from hfoct.acquisition.preferences import AcquisitionPreferences
from hfoct.acquisition.presets import list_presets, load_preset, save_preset
from hfoct.acquisition.runner import (
    AutoConfirmListener,
    ConsoleListener,
    MeasurementListener,
    MeasurementPhase,
    MeasurementProgress,
    MeasurementRunner,
    MeasurementSummary,
    RateCheck,
    ReservationProvider,
    RunStatus,
    TakeResult,
    TakeStatus,
    check_rate,
)
from hfoct.acquisition.store import Hdf5Store, MeasurementStore

if TYPE_CHECKING:
    from hfoct.acquisition.views import MeasurementView

    from hfoct.acquisition.session import AcquisitionSession

# Qt classes, imported on first access: name -> module.
_LAZY = {
    "AcquisitionSession": "hfoct.acquisition.session",
    "MeasurementView": "hfoct.acquisition.views",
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
    "AcquisitionPreferences",
    "AcquisitionSession",
    "AutoConfirmListener",
    "BackgroundOptions",
    "ConsoleListener",
    "CostModel",
    "ErrorPolicy",
    "Estimate",
    "ExplicitLineTimes",
    "FixedDuration",
    "FixedIntegration",
    "FixedLines",
    "FixedPeriods",
    "FractionOfLineTime",
    "FrequencyGrid",
    "Hdf5Store",
    "LineTimeMinus",
    "Measurement",
    "MeasurementConfig",
    "MeasurementConfigError",
    "MeasurementError",
    "MeasurementFormatError",
    "MeasurementListener",
    "MeasurementPhase",
    "MeasurementPlan",
    "MeasurementProgress",
    "MeasurementRunner",
    "MeasurementSetupError",
    "MeasurementStore",
    "MeasurementSummary",
    "MeasurementView",
    "PlanContext",
    "PlanIssue",
    "PresetError",
    "RateCheck",
    "ReservationProvider",
    "RunStatus",
    "SaveOptions",
    "StorageError",
    "SweepPoint",
    "Take",
    "TakeData",
    "TakeResult",
    "TakeStatus",
    "check_rate",
    "list_presets",
    "load_measurement",
    "load_preset",
    "plan_measurement",
    "save_preset",
]

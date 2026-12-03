"""Fixtures of the acquisition tests: simulator on a virtual clock, listener."""

import dataclasses
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from hfoct.acquisition import (
    BackgroundOptions,
    ErrorPolicy,
    ExplicitLineTimes,
    FixedIntegration,
    FixedLines,
    Hdf5Store,
    MeasurementConfig,
    MeasurementRunner,
    SaveOptions,
)
from hfoct.processing import ProcessingConfig, Processor
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    SimulatedDriver,
    SimulationModel,
    SpectrometerController,
    VirtualClock,
)

CLOCK_START_S = 100.0


@pytest.fixture
def clock() -> VirtualClock:
    """A virtual clock: the tests never depend on real time."""
    return VirtualClock(CLOCK_START_S)


@pytest.fixture
def model() -> SimulationModel:
    """A noiseless model, so the lines are a function of their time."""
    return SimulationModel(noise_counts=0.0)


@pytest.fixture
def driver(clock: VirtualClock, model: SimulationModel) -> SimulatedDriver:
    """A simulated device on the virtual clock."""
    return SimulatedDriver(model, clock=clock, seed=1)


@pytest.fixture
def controller(driver: SimulatedDriver) -> Iterator[SpectrometerController]:
    """A controller connected to the simulator with ``DEFAULT_SETTINGS``."""
    controller = SpectrometerController(driver)
    controller.connect("sim", DEFAULT_SETTINGS)
    yield controller
    controller.shutdown(timeout_s=1.0)


@pytest.fixture
def processor(controller: SpectrometerController) -> Processor:
    """Processor of the session, with the default band and no background."""
    info = controller.info
    assert info is not None
    return Processor(info.wavelength_nm, ProcessingConfig())


class Listener:
    """Records every notification; covers the arm by turning fringes off.

    ``ask("Tapa…")`` replaces the model of the simulator with one of
    visibility 0 (sample arm blocked) and ``ask("Destapa…")`` restores it.
    Hooks let a test act at a given moment.
    """

    def __init__(self, driver: SimulatedDriver, *, answer: bool = True) -> None:
        """Create the listener for ``driver``."""
        self.driver = driver
        self.model = driver.model
        self.answer = answer
        self.events: list[tuple[str, Any]] = []
        self.on_take_hook: Callable[[Any], None] | None = None
        self.on_progress_hook: Callable[[Any], None] | None = None

    def on_phase(self, phase: object) -> None:
        """Record a phase."""
        self.events.append(("phase", phase))

    def on_plan(self, plan: object) -> None:
        """Record the plan."""
        self.events.append(("plan", plan))

    def on_progress(self, progress: Any) -> None:  # noqa: ANN401
        """Record progress and call the hook."""
        self.events.append(("progress", progress))
        if self.on_progress_hook is not None:
            self.on_progress_hook(progress)

    def on_take(self, result: Any) -> None:  # noqa: ANN401
        """Record a take and call the hook."""
        self.events.append(("take", result))
        if self.on_take_hook is not None:
            self.on_take_hook(result)

    def on_warning(self, message: str) -> None:
        """Record a warning."""
        self.events.append(("warning", message))

    def ask(self, message: str) -> bool:
        """Cover or uncover the arm and answer."""
        self.events.append(("ask", message))
        if message.startswith("Tapa"):
            self.driver.model = dataclasses.replace(self.model, visibility=0.0)
        else:
            self.driver.model = self.model
        return self.answer

    def values(self, kind: str) -> list[Any]:
        """Return the payloads of one kind of event."""
        return [payload for name, payload in self.events if name == kind]


@pytest.fixture
def listener(driver: SimulatedDriver) -> Listener:
    """A recording listener that answers yes."""
    return Listener(driver)


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    """Folder of the measurements."""
    return tmp_path / "datos"


@pytest.fixture
def make_runner(
    controller: SpectrometerController, data_root: Path, listener: Listener
) -> Callable[..., MeasurementRunner]:
    """Build a runner on the controller, without real waits on renames."""

    def make(**kwargs: Any) -> MeasurementRunner:  # noqa: ANN401
        kwargs.setdefault("listener", listener)
        kwargs.setdefault("store", Hdf5Store(data_root, rename_delay_s=0.0))
        return MeasurementRunner(controller, data_root, **kwargs)

    return make


def quick_config(**overrides: Any) -> MeasurementConfig:  # noqa: ANN401
    """Two short points, raw only, no background: fast to run."""
    values: dict[str, Any] = {
        "name": "prueba",
        "sweep": ExplicitLineTimes((100.0, 200.0)),
        "integration": FixedIntegration(20),
        "length": FixedLines(200),
        "save": SaveOptions(peaks=False),
        "background": BackgroundOptions(capture=False),
        "errors": ErrorPolicy(retry_delay_s=0.5),
    }
    values.update(overrides)
    return MeasurementConfig(**values)

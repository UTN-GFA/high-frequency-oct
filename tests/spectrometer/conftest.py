"""Fixtures of the spectrometer tests: virtual clock, simulator and controller."""

from collections.abc import Iterator

import pytest

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    SimulatedDriver,
    SimulationModel,
    SpectrometerController,
    VirtualClock,
)
from tests.spectrometer.helpers import Recorder

# A virtual origin far from 0, so no time is accidentally falsy or negative.
CLOCK_START_S = 100.0


@pytest.fixture
def clock() -> VirtualClock:
    """A virtual clock: the tests never depend on real time."""
    return VirtualClock(CLOCK_START_S)


@pytest.fixture
def model() -> SimulationModel:
    """A noiseless model, so generated lines are a function of their time."""
    return SimulationModel(noise_counts=0.0)


@pytest.fixture
def driver(clock: VirtualClock, model: SimulationModel) -> SimulatedDriver:
    """A simulated device on the virtual clock."""
    return SimulatedDriver(model, clock=clock, seed=1)


@pytest.fixture
def recorder() -> Recorder:
    """A listener that records every callback."""
    return Recorder()


@pytest.fixture
def controller(
    driver: SimulatedDriver, recorder: Recorder
) -> Iterator[SpectrometerController]:
    """A controller connected to the simulator with ``DEFAULT_SETTINGS``."""
    controller = SpectrometerController(driver)
    controller.add_listener(recorder)
    controller.connect("sim", DEFAULT_SETTINGS)
    yield controller
    controller.shutdown(timeout_s=1.0)

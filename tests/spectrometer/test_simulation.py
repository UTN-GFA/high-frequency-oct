"""Tests of the simulator: clock, signal, ring, manual rules and faults (A9)."""

import numpy as np
import pytest

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    CommandRejectedError,
    CommunicationError,
    Fault,
    SensorSettings,
    SimulatedDriver,
    SimulationModel,
    VirtualClock,
)

L = 100
BLOCK = L * DEFAULT_SETTINGS.line_time_us * 1e-6


def opened(driver: SimulatedDriver) -> SimulatedDriver:
    """Open and configure the simulated device as the controller does."""
    driver.open("sim")
    driver.configure(None, DEFAULT_SETTINGS)
    return driver


def test_virtual_clock() -> None:
    """sleep() and advance() move the time; it never goes back."""
    clock = VirtualClock(5.0)
    assert clock.now() == 5.0
    clock.sleep(0.25)
    clock.advance(0.75)
    clock.sleep(-1.0)
    assert clock.now() == pytest.approx(6.0)
    with pytest.raises(ValueError, match="cannot go back"):
        clock.advance(-0.1)


def test_opd_is_the_sinusoidal_motion() -> None:
    """OPD(t) = OPD₀ − β·sin(2πft), in nm."""
    model = SimulationModel()
    period = 1 / model.modulation_frequency_hz
    assert model.opd_nm(0.0) == pytest.approx(300_000.0)
    assert model.opd_nm(period / 4) == pytest.approx(250_000.0)
    np.testing.assert_allclose(model.opd_nm(np.array([0.0, period])), 300_000.0)


def test_counts_follow_cos_k_opd() -> None:
    """The fringes are cos(k·OPD) with k = 2π/λ in rad/nm and OPD in nm."""
    model = SimulationModel(noise_counts=0.0, amplitude_counts=1000.0, base_counts=0.0)
    times = np.array([0.0, 0.3, 1.1])
    counts = model.counts(times).astype(np.float64)
    wavenumber = 2 * np.pi / model.wavelength_nm()
    center = wavenumber.mean()
    width = model.source_width_fraction * np.ptp(wavenumber)
    envelope = model.amplitude_counts * np.exp(-(((wavenumber - center) / width) ** 2))
    fringes = counts / envelope - 1.0
    expected = model.visibility * np.cos(np.outer(model.opd_nm(times), wavenumber))
    strong = envelope > 500  # where rounding to integers is negligible
    np.testing.assert_allclose(fringes[:, strong], expected[:, strong], atol=2e-3)


def test_counts_are_uint16_and_saturate() -> None:
    """Counts are rounded uint16, clipped to 2^bit_depth − 1."""
    model = SimulationModel(noise_counts=0.0, amplitude_counts=3000.0)
    times = np.linspace(0, 1, 7)
    twelve = model.counts(times, bit_depth=12)
    ten = model.counts(times, bit_depth=10)
    assert twelve.dtype == np.uint16
    assert twelve.shape == (7, 2048)
    assert twelve.flags.c_contiguous
    assert twelve.max() <= 4095
    assert ten.max() == 1023
    assert np.count_nonzero(ten == 1023) > np.count_nonzero(twelve == 4095)


def test_amplitude_scales_with_integration_time() -> None:
    """A · (int / 90 µs): half the integration, half the signal above the base."""
    model = SimulationModel(noise_counts=0.0, base_counts=0.0, visibility=0.0)
    full = model.counts(np.zeros(1), integration_time_us=90).astype(float)
    half = model.counts(np.zeros(1), integration_time_us=45).astype(float)
    np.testing.assert_allclose(half, full / 2, atol=1.0)


def test_noise_is_reproducible_with_a_seed() -> None:
    """The same seed gives the same noisy lines."""
    model = SimulationModel(noise_counts=5.0)
    first = model.counts(np.zeros(2), rng=np.random.default_rng(3))
    second = model.counts(np.zeros(2), rng=np.random.default_rng(3))
    np.testing.assert_array_equal(first, second)
    assert not np.array_equal(first, model.counts(np.zeros(2)))


def test_identity_and_cameras() -> None:
    """The simulator is "sim", a Cobra SRC with L = 100 and P = 2048."""
    driver = SimulatedDriver()
    assert driver.list_cameras() == ["sim"]
    identity = driver.open("sim")
    assert identity.model == "Cobra SRC (simulado)"
    assert (identity.lines_per_frame, identity.n_pixels) == (100, 2048)
    assert (identity.bits_per_pixel, identity.bytes_per_pixel) == (12, 2)
    assert identity.grabber_serial is None
    with pytest.raises(CommunicationError):
        driver.open("img0")


def test_manual_rules_are_asserted() -> None:
    """Commands before init, while scanning or breaking int <= ltm − 2 fail."""
    driver = SimulatedDriver()
    with pytest.raises(AssertionError, match="init"):
        driver.configure(None, DEFAULT_SETTINGS)
    opened(driver)
    driver.start_acquisition(8)
    with pytest.raises(AssertionError, match="adquisición"):
        driver.configure(DEFAULT_SETTINGS, DEFAULT_SETTINGS)
    driver.stop_acquisition()
    # Lying about the current ltm makes the plan send int 500 with ltm 100.
    liar = SensorSettings(187, 255, 90, 1000)
    with pytest.raises(AssertionError, match="ltm"):
        driver.configure(liar, SensorSettings(187, 255, 500, 600))


def test_ring_has_the_imaq_semantics() -> None:
    """The count is floor((t − t0) / (L·T)); only n_slots blocks remain."""
    clock = VirtualClock()
    driver = opened(SimulatedDriver(SimulationModel(noise_counts=0), clock=clock))
    assert driver.start_acquisition(8) == 8
    assert driver.poll(0.0) == 0
    assert driver.poll(0.1) == 1  # sleeps exactly to the first block
    assert clock.now() == pytest.approx(BLOCK)
    clock.advance(29 * BLOCK)
    assert driver.poll(0.1) == 30  # returns at once: new blocks arrived
    raw = driver.read(0, 30)
    assert raw.first_frame == 22  # pylablib keeps 30 − 8 (IMAQ semantics)
    assert raw.lines.shape == (8 * L, 2048)
    assert driver.read(30, 40).lines.shape[0] == 0  # not acquired yet


def test_ring_is_trimmed_like_pylablib() -> None:
    """Rings larger than max_buffer_frames are trimmed silently."""
    driver = opened(SimulatedDriver(max_buffer_frames=16))
    assert driver.start_acquisition(500) == 16


def test_command_faults_are_partial() -> None:
    """A command fault leaves the commands before it applied, like the device."""
    driver = opened(SimulatedDriver())
    driver.inject(Fault.command_err(after=2))
    with pytest.raises(CommandRejectedError) as excinfo:
        driver.configure(DEFAULT_SETTINGS, SensorSettings(194, 0, 90, 100))
    assert excinfo.value.command == "offset 0"
    assert driver.registers["gain"] == 194
    assert driver.registers["offset"] == 255
    driver.inject(Fault.serial_timeout())
    with pytest.raises(CommunicationError):
        driver.configure(None, DEFAULT_SETTINGS)


def test_stall_and_clear() -> None:
    """STALL freezes m; clearing resumes from the same block."""
    clock = VirtualClock()
    driver = opened(SimulatedDriver(clock=clock))
    driver.start_acquisition(8)
    clock.advance(3 * BLOCK)
    driver.inject(Fault.stall())
    clock.advance(10 * BLOCK)
    assert driver.poll(0.1) == 3
    driver.clear_faults()
    assert driver.poll(0.0) == 3
    assert driver.poll(0.1) == 4


def test_overwrite_and_grabber_lost_faults() -> None:
    """OVERWRITE skips the first blocks of the next read; GRABBER_LOST counts."""
    clock = VirtualClock()
    driver = opened(SimulatedDriver(clock=clock))
    driver.start_acquisition(8)
    clock.advance(5 * BLOCK)
    driver.inject(Fault.overwrite(2))
    raw = driver.read(1, 5)
    assert raw.first_frame == 3
    assert raw.lines.shape[0] == 2 * L
    assert driver.read(1, 5).first_frame == 1  # only the next read
    driver.inject(Fault.grabber_lost(4))
    assert driver.grabber_lost_frames() == 4


def test_read_without_acquisition() -> None:
    """read() needs a running acquisition."""
    with pytest.raises(CommunicationError):
        opened(SimulatedDriver()).read(0, 1)

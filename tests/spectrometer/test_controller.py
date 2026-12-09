"""Tests of SpectrometerController with SimulatedDriver and VirtualClock.

Reservations and preemption, the pending request and its expiry, the settings
lock, ``read_latest`` with discards, ``read_lines`` with losses, cancellation,
a ``generation`` change in the middle of a read, and the trimmed ring.
"""

import logging
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    Calibration,
    CommandRejectedError,
    CommunicationError,
    Fault,
    Frame,
    LinesLostError,
    NotConnectedError,
    PreemptedError,
    ReadCancelledError,
    ReadRequestError,
    ReadTimeoutError,
    ReservationError,
    ReservationTimeoutError,
    SensorSettings,
    SettingsLockedError,
    SimulatedDriver,
    SimulationModel,
    SpectrometerBusyError,
    SpectrometerController,
    StreamProfile,
    VirtualClock,
)
from tests.spectrometer.helpers import Recorder, Worker, wait_until

State = SpectrometerController.State
L = 100
T = DEFAULT_SETTINGS.line_time_us * 1e-6
BLOCK = L * T
FAST = SensorSettings(187, 255, 40, 50)
# Waiting forever in virtual time: a stalled read never times out in a test.
FOREVER_S = 1e9
# read_lines() copies block 0, then the reader stalls 6 s (600 blocks) with a
# MEASUREMENT ring of 500 blocks: m = 601 and, with the one-slot margin of A5,
# the oldest safe block is 601 − 500 + 1 = 102, so blocks 1–101 are lost.
LOST_AFTER_6_S = 101


def expected_lines(driver: SimulatedDriver, frame: Frame) -> np.ndarray:
    """Lines the noiseless simulator generates at the frame's times."""
    return driver.model.counts(
        frame.line_times_s,
        integration_time_us=frame.settings.integration_time_us,
        bit_depth=frame.settings.bit_depth,
    )


def assert_dated_correctly(driver: SimulatedDriver, frame: Frame) -> None:
    """The content of every line is the one generated at its reconstructed time."""
    np.testing.assert_array_equal(frame.lines, expected_lines(driver, frame))


# -- connection ------------------------------------------------------------------


def test_connect_reports_info_and_notifies(
    controller: SpectrometerController, recorder: Recorder
) -> None:
    """A4 with the simulator: info, applied settings and the listener calls."""
    info = controller.info
    assert info is not None
    assert controller.state is State.CONNECTED
    assert info.camera_id == "sim"
    assert info.n_pixels == 2048
    assert info.lines_per_frame == L
    assert info.max_read_lines == 524_288
    assert info.grabber_serial is None
    assert info.wavelength_nm[0] == pytest.approx(794.223)
    assert "sin documentar" in info.calibration_source
    assert controller.settings == DEFAULT_SETTINGS
    assert recorder.values("on_state") == [State.CONNECTING, State.CONNECTED]
    assert recorder.values("on_info") == [info]
    assert recorder.values("on_settings") == [DEFAULT_SETTINGS]


def test_connect_scans_with_the_settings(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """After connecting the sensor scans with the requested registers."""
    assert driver.commands[:3] == ["init", "lsc 0", "ats 0"]
    assert driver.scanning
    registers = driver.registers
    assert (registers["gain"], registers["offset"]) == (187, 255)
    assert (registers["int"], registers["ltm"]) == (90, 100)


def test_connect_twice_is_a_runtime_error(controller: SpectrometerController) -> None:
    """connect() only works while disconnected."""
    with pytest.raises(RuntimeError):
        controller.connect("sim")


def test_failed_connection_leaves_it_disconnected(driver: SimulatedDriver) -> None:
    """A rejected command while connecting closes and returns to DISCONNECTED."""
    driver.inject(Fault.command_err(after=3))  # init, lsc 0 and ats 0 pass
    controller = SpectrometerController(driver)
    with pytest.raises(CommandRejectedError):
        controller.connect("sim")
    assert controller.state is State.DISCONNECTED
    assert controller.info is None
    controller.connect("sim")
    assert controller.state is State.CONNECTED
    controller.shutdown()


def test_unknown_camera(driver: SimulatedDriver) -> None:
    """Opening a camera the driver does not know is a CommunicationError."""
    controller = SpectrometerController(driver)
    assert controller.list_cameras() == ["sim"]
    with pytest.raises(CommunicationError):
        controller.connect("img0")
    assert controller.state is State.DISCONNECTED


def test_invalid_calibration_falls_back_to_default(
    driver: SimulatedDriver, recorder: Recorder, tmp_path: Path
) -> None:
    """An invalid calibration file connects with the default and warns."""
    path = tmp_path / "decreasing.json"
    path.write_text(
        '{"format_version": 1, "coefficients_nm": [880, -0.04], "source": "mala"}',
        encoding="utf-8",
    )
    controller = SpectrometerController(driver)
    controller.add_listener(recorder)
    info = controller.connect("sim", calibration=path)
    assert "sin documentar" in info.calibration_source
    assert len(recorder.values("on_warning")) == 1
    controller.shutdown()


def test_calibration_object_is_used(driver: SimulatedDriver) -> None:
    """A Calibration passed to connect() defines the wavelength axis."""
    calibration = Calibration((800.0, 0.05), source="prueba", date="2026-11-30")
    with SpectrometerController(driver) as controller:
        info = controller.connect("sim", calibration=calibration)
        assert info.calibration_source == "prueba"
        assert info.calibration_date == "2026-11-30"
        assert info.wavelength_nm[-1] == pytest.approx(800.0 + 0.05 * 2047)


# -- reservations ----------------------------------------------------------------


def test_reserve_needs_a_connection(driver: SimulatedDriver) -> None:
    """Reserving while disconnected is NotConnectedError."""
    with pytest.raises(NotConnectedError):
        SpectrometerController(driver).reserve("acquisition")


def test_exclusive_reservation_refuses_the_others(
    controller: SpectrometerController, recorder: Recorder
) -> None:
    """A non-preemptible owner makes every other request fail at once."""
    with controller.reserve("acquisition") as reservation:
        assert reservation.active
        assert controller.owner == "acquisition"
        with pytest.raises(SpectrometerBusyError):
            controller.reserve("live_view", preemptible=True)
        with pytest.raises(SpectrometerBusyError):
            controller.reserve("other")
    assert not reservation.active
    assert controller.owner is None
    reservation.release()  # idempotent
    assert recorder.values("on_owner") == ["acquisition", None]


def test_preemptible_owner_cannot_be_preempted_by_another_preemptible(
    controller: SpectrometerController,
) -> None:
    """Only a non-preemptible request preempts."""
    with controller.reserve("live_view", preemptible=True) as live:
        with pytest.raises(SpectrometerBusyError):
            controller.reserve("other_view", preemptible=True)
        assert not live.preemption_requested


def live_loop(reservation_box: list, controller: SpectrometerController) -> str:
    """Reserve as the live view and read until preempted, then release."""
    with controller.reserve("live_view", preemptible=True) as live:
        reservation_box.append(live)
        with live.open_stream(StreamProfile.LIVE) as stream:
            while True:
                try:
                    stream.read_latest()
                except PreemptedError:
                    return "preempted"


def test_preemption_hands_over_without_a_none_owner(
    controller: SpectrometerController, recorder: Recorder
) -> None:
    """The live view is preempted, releases, and the owner passes directly."""
    box: list = []
    worker = Worker(lambda: live_loop(box, controller))
    wait_until(lambda: controller.owner == "live_view")
    with controller.reserve("acquisition", lock_settings=True) as acquisition:
        assert acquisition.active
        assert worker.result() == "preempted"
        assert box[0].preemption_requested
        assert controller.settings_locked
    assert recorder.values("on_preemption_requested") == ["live_view"]
    assert recorder.values("on_owner") == ["live_view", "acquisition", None]
    assert recorder.values("on_settings_locked") == [True, False]


def test_preemption_fails_a_blocked_read_quickly(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """A read waiting on a stalled ring raises PreemptedError in < 0.1 s."""
    driver.inject(Fault.stall())
    live = controller.reserve("live_view", preemptible=True)
    stream = live.open_stream()
    preempted_at: list[float] = []

    def blocked_read() -> None:
        try:
            stream.read_latest(timeout_s=FOREVER_S)
        except PreemptedError:
            preempted_at.append(time.perf_counter())
        finally:
            live.release()

    worker = Worker(blocked_read)
    wait_until(lambda: driver.max_poll_timeout_s > 0)
    requested_at = time.perf_counter()
    acquisition = controller.reserve("acquisition")
    worker.wait()
    assert preempted_at
    assert preempted_at[0] - requested_at < 0.1
    assert driver.max_poll_timeout_s <= 0.1
    acquisition.release()


def test_only_one_pending_request(controller: SpectrometerController) -> None:
    """While a request waits for the preemption, a third one is busy at once."""
    live = controller.reserve("live_view", preemptible=True)
    waiting = Worker(lambda: controller.reserve("acquisition", timeout_s=5.0))
    wait_until(lambda: live.preemption_requested)
    with pytest.raises(SpectrometerBusyError) as excinfo:
        controller.reserve("other", timeout_s=5.0)
    assert not isinstance(excinfo.value, ReservationTimeoutError)
    live.release()
    acquisition = waiting.result()
    assert controller.owner == "acquisition"
    acquisition.release()


def test_pending_request_expires_and_the_mark_stays(
    controller: SpectrometerController, recorder: Recorder
) -> None:
    """The request is withdrawn on timeout; the live view stays marked."""
    live = controller.reserve("live_view", preemptible=True)
    with pytest.raises(ReservationTimeoutError):
        controller.reserve("acquisition", timeout_s=0.05)
    assert controller.owner == "live_view"
    assert live.preemption_requested
    with pytest.raises(PreemptedError):
        live.open_stream()
    # The pending request was withdrawn: a new one waits again instead of
    # being refused as a second pending request.
    with pytest.raises(ReservationTimeoutError):
        controller.reserve("acquisition", timeout_s=0.05)
    live.release()
    assert controller.owner is None
    assert recorder.values("on_owner") == ["live_view", None]
    with controller.reserve("acquisition"):
        assert controller.owner == "acquisition"


# -- settings --------------------------------------------------------------------


def test_lock_settings(controller: SpectrometerController, recorder: Recorder) -> None:
    """With lock_settings the panel is refused and only the owner applies."""
    with controller.reserve("acquisition", lock_settings=True) as reservation:
        assert controller.settings_locked
        with pytest.raises(SettingsLockedError):
            controller.apply_requested(FAST)
        assert reservation.apply_settings(FAST) == FAST
        assert reservation.settings == FAST
    assert not controller.settings_locked
    assert recorder.values("on_settings_locked") == [True, False]
    assert recorder.values("on_settings") == [DEFAULT_SETTINGS, FAST]
    with controller.reserve("live_view", preemptible=True) as live:
        with pytest.raises(ReservationError):
            live.apply_settings(DEFAULT_SETTINGS)


def test_identical_settings_are_a_no_op(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """Applying the settings in force sends nothing and restarts nothing."""
    sent = len(driver.commands)
    assert controller.apply_requested(DEFAULT_SETTINGS) == DEFAULT_SETTINGS
    assert len(driver.commands) == sent


def test_panel_request_restarts_the_live_stream(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """A3 step 6: the stream restarts with generation + 1 and new settings."""
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            first = stream.read_latest()
            assert stream.generation == 0
            assert controller.apply_requested(FAST) == FAST
            assert stream.generation == 1
            assert stream.settings == FAST
            second = stream.read_latest()
    assert first.settings == DEFAULT_SETTINGS
    assert second.settings == FAST
    assert second.sequence == first.sequence + 1
    assert second.lost_lines == 0
    np.testing.assert_allclose(np.diff(second.line_times_s), 50e-6, rtol=1e-6)
    assert_dated_correctly(driver, second)
    assert driver.commands[-4:] == ["lsc 0", "int 40", "ltm 50", "lsc 1"]


def test_panel_request_waits_for_read_lines(controller: SpectrometerController) -> None:
    """A panel request during read_lines() is applied after it, never inside."""
    live = controller.reserve("live_view", preemptible=True)
    reading = threading.Event()
    proceed = threading.Event()

    def progress(lines: int) -> None:
        reading.set()
        proceed.wait(5.0)

    reader = Worker(lambda: live.read_lines(300, progress=progress))
    reading.wait(5.0)
    applier = Worker(lambda: controller.apply_requested(FAST))
    time.sleep(0.05)
    assert not applier.done()  # it cannot finish while read_lines runs
    proceed.set()
    frame = reader.result()
    assert applier.result() == FAST
    assert frame.settings == DEFAULT_SETTINGS
    assert frame.n_lines == 300
    live.release()


def test_failed_apply_restores_the_previous_settings(
    controller: SpectrometerController, driver: SimulatedDriver, recorder: Recorder
) -> None:
    """A3: a rejected command restores everything, then re-raises."""
    driver.inject(Fault.command_err(after=1))  # lsc 0 passes, int 40 fails
    with controller.reserve("acquisition", lock_settings=True) as reservation:
        with pytest.raises(CommandRejectedError) as excinfo:
            reservation.apply_settings(FAST)
        assert excinfo.value.command == "int 40"
        assert controller.settings == DEFAULT_SETTINGS
        assert controller.state is State.CONNECTED
        registers = driver.registers
        assert (registers["int"], registers["ltm"], registers["lsc"]) == (90, 100, 1)
        frame = reservation.read_lines(100)
    assert frame.settings == DEFAULT_SETTINGS
    assert recorder.values("on_settings") == [DEFAULT_SETTINGS]


def test_failed_restore_goes_to_faulted(
    controller: SpectrometerController, driver: SimulatedDriver, recorder: Recorder
) -> None:
    """If the restoration also fails, the state is FAULTED until disconnect."""
    driver.inject(Fault.serial_timeout(n=100, after=1))
    reservation = controller.reserve("acquisition", lock_settings=True)
    with pytest.raises(CommunicationError) as excinfo:
        reservation.apply_settings(FAST)
    assert any("FAULTED" in note for note in excinfo.value.__notes__)
    assert controller.state is State.FAULTED
    assert State.FAULTED in recorder.values("on_state")
    with pytest.raises(CommunicationError):
        reservation.read_lines(100)
    with pytest.raises(CommunicationError):
        controller.apply_requested(DEFAULT_SETTINGS)
    reservation.release()
    with pytest.raises(CommunicationError):
        controller.reserve("live_view", preemptible=True)
    driver.clear_faults()
    controller.disconnect()
    assert controller.state is State.DISCONNECTED


# -- read_latest -------------------------------------------------------------------


def test_read_latest_dates_lines_by_index(
    controller: SpectrometerController, driver: SimulatedDriver, clock: VirtualClock
) -> None:
    """With a virtual clock the anchor is exact: t(n) = t0 + (n + 1)·T."""
    with controller.reserve("live_view", preemptible=True) as live:
        started_at = clock.now()
        with live.open_stream() as stream:
            frame = stream.read_latest()
    assert frame.n_lines == L
    assert frame.sequence == 0
    assert frame.lost_lines == 0
    np.testing.assert_allclose(
        frame.line_times_s, started_at + (np.arange(L) + 1) * T, rtol=0, atol=1e-9
    )
    assert_dated_correctly(driver, frame)
    assert not frame.lines.flags.writeable


def test_read_latest_discards_old_blocks(
    controller: SpectrometerController, driver: SimulatedDriver, clock: VirtualClock
) -> None:
    """Blocks that arrived while not reading are skipped, not lost."""
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            first = stream.read_latest()
            clock.advance(5 * BLOCK)
            second = stream.read_latest()
            status = stream.status()
    assert second.lost_lines == 0
    assert second.sequence == 1
    assert second.line_times_s[0] - first.line_times_s[0] == pytest.approx(5 * BLOCK)
    assert status.skipped_lines_total == 4 * L
    assert status.lost_lines_total == 0
    assert_dated_correctly(driver, second)


def test_read_latest_counts_overwritten_blocks(
    controller: SpectrometerController, clock: VirtualClock
) -> None:
    """Blocks overwritten before the read are lost: oldest − (last + 1) blocks."""
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            stream.read_latest()  # block 0
            n_slots = stream.buffer_frames
            clock.advance(40 * BLOCK)  # 41 blocks complete
            frame = stream.read_latest()
            status = stream.status()
    oldest = 41 - n_slots + 1
    assert frame.lost_lines == (oldest - 1) * L
    assert status.lost_lines_total == frame.lost_lines
    assert status.skipped_lines_total == (40 - oldest) * L


def test_read_latest_timeout_keeps_the_stream(
    controller: SpectrometerController,
    driver: SimulatedDriver,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A timeout shorter than a block is normal (DEBUG); the stream survives."""
    driver.inject(Fault.stall())
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            with caplog.at_level(logging.DEBUG, logger="hfoct.spectrometer.controller"):
                with pytest.raises(ReadTimeoutError):
                    stream.read_latest(timeout_s=BLOCK / 2)
                with pytest.raises(ReadTimeoutError):
                    stream.read_latest()
            levels = [r.levelno for r in caplog.records if "No llegó" in r.getMessage()]
            assert levels == [logging.DEBUG, logging.WARNING]
            driver.clear_faults()
            assert stream.read_latest().n_lines == L


def test_read_latest_cancel(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """Setting cancel aborts a blocked read."""
    driver.inject(Fault.stall())
    cancel = threading.Event()
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            worker = Worker(
                lambda: stream.read_latest(timeout_s=FOREVER_S, cancel=cancel)
            )
            wait_until(lambda: driver.max_poll_timeout_s > 0)
            cancel.set()
            assert isinstance(worker.error(), ReadCancelledError)


def test_generation_change_while_waiting(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """The I/O thread restarts the stream while the owner waits for a block."""
    driver.inject(Fault.stall())
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            worker = Worker(lambda: stream.read_latest(timeout_s=FOREVER_S))
            wait_until(lambda: driver.max_poll_timeout_s > 0)
            assert controller.apply_requested(FAST) == FAST
            driver.clear_faults()
            frame = worker.result()
            assert stream.generation == 1
    assert frame.settings == FAST
    assert frame.lost_lines == 0
    assert_dated_correctly(driver, frame)


class RestartingDriver(SimulatedDriver):
    """Simulator that runs a hook inside read(), between poll() and the copy check."""

    hook = None

    def read(self, first: int, stop: int):  # noqa: ANN201
        """Read, then run the hook once (as the I/O thread would)."""
        raw = super().read(first, stop)
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        return raw


def test_generation_change_during_the_copy_discards_it(
    clock: VirtualClock, model: SimulationModel
) -> None:
    """A5: if generation changed after read(), the copy is discarded."""
    driver = RestartingDriver(model, clock=clock)
    with SpectrometerController(driver) as controller:
        controller.connect("sim")
        with controller.reserve("live_view", preemptible=True) as live:
            with live.open_stream() as stream:
                driver.hook = lambda: controller.apply_requested(FAST)
                frame = stream.read_latest()
                assert stream.generation == 1
    assert frame.settings == FAST
    assert frame.sequence == 0
    assert_dated_correctly(driver, frame)


def test_overwrite_fault_counts_the_missing_block(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """A block the driver reports as overwritten is lost, and carried over."""
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            stream.read_latest()
            driver.inject(Fault.overwrite(1))
            frame = stream.read_latest()
            assert frame.lost_lines == L
            assert frame.sequence == 1
            assert stream.status().lost_lines_total == L


def test_grabber_lost_frames_are_reported(
    controller: SpectrometerController,
    driver: SimulatedDriver,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """LOST_FRAMES increases are logged and shown in status(), not in lost_lines."""
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream() as stream:
            driver.inject(Fault.grabber_lost(3))
            with caplog.at_level(logging.WARNING):
                frame = stream.read_latest()
            assert stream.status().grabber_lost_frames == 3
    assert frame.lost_lines == 0
    assert any("LOST_FRAMES" in r.getMessage() for r in caplog.records)


# -- read_lines --------------------------------------------------------------------


def test_read_lines_returns_consecutive_lines(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """N lines from ceil(N / L) blocks, consecutive, with progress."""
    progress: list[int] = []
    with controller.reserve("acquisition", lock_settings=True) as reservation:
        frame = reservation.read_lines(250, progress=progress.append)
        assert not driver.acquiring  # the temporary stream is closed
    assert frame.n_lines == 250
    assert frame.lost_lines == 0
    assert frame.sequence == 0
    np.testing.assert_allclose(np.diff(frame.line_times_s), T, rtol=1e-6)
    assert progress[-1] == 250
    assert progress == sorted(progress)
    assert frame.lines.flags.c_contiguous
    assert not frame.lines.flags.writeable
    assert_dated_correctly(driver, frame)


def test_read_lines_detects_losses(
    controller: SpectrometerController, driver: SimulatedDriver, clock: VirtualClock
) -> None:
    """A reader slower than the ring raises LinesLostError by default."""

    def slow(lines: int) -> None:
        clock.advance(6.0)  # the MEASUREMENT ring retains 5 s

    with controller.reserve("acquisition") as reservation:
        with pytest.raises(LinesLostError) as excinfo:
            reservation.read_lines(1000, progress=slow)
        assert excinfo.value.lost_lines == LOST_AFTER_6_S * L
        assert not driver.acquiring
        assert reservation.read_lines(100).n_lines == 100  # usable again


def test_read_lines_allow_loss_returns_real_lines(
    controller: SpectrometerController, driver: SimulatedDriver, clock: VirtualClock
) -> None:
    """With allow_loss it keeps reading N real lines; the gap shows in the times."""
    advanced: list[bool] = []

    def slow_once(lines: int) -> None:
        if not advanced:
            advanced.append(True)
            clock.advance(6.0)

    with controller.reserve("acquisition") as reservation:
        frame = reservation.read_lines(1000, progress=slow_once, allow_loss=True)
    assert frame.n_lines == 1000
    assert frame.lost_lines == LOST_AFTER_6_S * L
    steps = np.diff(frame.line_times_s) / T
    assert np.count_nonzero(steps > 1.5) == 1
    assert steps.max() == pytest.approx(frame.lost_lines + 1)
    assert_dated_correctly(driver, frame)


def test_blocks_overwritten_during_the_copy_are_lost(
    clock: VirtualClock, model: SimulationModel
) -> None:
    """A5 post-copy check: blocks overwritten while copying are dropped."""
    driver = SimulatedDriver(
        model, clock=clock, max_buffer_frames=8, copy_s_per_block=BLOCK / 2
    )
    advanced: list[bool] = []

    def slow_once(lines: int) -> None:
        if not advanced:
            advanced.append(True)
            clock.advance(5 * BLOCK)

    # Block 0 is copied by 1.5 B; the stall leaves m = 6 at 6.5 B. Copying
    # blocks 1–5 takes 2.5 B, so m' = 9 and the oldest safe block is
    # 9 − 8 + 1 = 2: block 1 may have been overwritten during the copy.
    with SpectrometerController(driver) as controller:
        controller.connect("sim")
        with controller.reserve("acquisition") as reservation:
            frame = reservation.read_lines(1500, progress=slow_once, allow_loss=True)
            advanced.clear()
            with pytest.raises(LinesLostError) as excinfo:
                reservation.read_lines(1500, progress=slow_once)
    assert frame.lost_lines == L
    assert excinfo.value.lost_lines == L
    assert frame.n_lines == 1500
    assert_dated_correctly(driver, frame)


def test_a_reader_that_never_catches_up_times_out(
    clock: VirtualClock, model: SimulationModel
) -> None:
    """If every copy is overwritten, read_lines ends with an explicit timeout."""
    driver = SimulatedDriver(
        model, clock=clock, max_buffer_frames=8, copy_s_per_block=BLOCK
    )

    def stall_once(lines: int, advanced: list[bool] = []) -> None:  # noqa: B006
        if not advanced:
            advanced.append(True)
            clock.advance(8 * BLOCK)

    with SpectrometerController(driver) as controller:
        controller.connect("sim")
        with controller.reserve("acquisition") as reservation:
            with pytest.raises(ReadTimeoutError, match="se perdieron todos"):
                reservation.read_lines(
                    1500, progress=stall_once, allow_loss=True, frame_timeout_s=0.2
                )


def test_read_lines_cancel(controller: SpectrometerController) -> None:
    """Setting cancel aborts read_lines and closes its stream."""
    cancel = threading.Event()
    with controller.reserve("acquisition") as reservation:
        with pytest.raises(ReadCancelledError):
            reservation.read_lines(1000, cancel=cancel, progress=lambda n: cancel.set())
        with pytest.raises(ReadCancelledError):
            reservation.read_lines(100, cancel=cancel)
        assert reservation.read_lines(100).n_lines == 100


def test_read_lines_timeout(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """A stalled grabber raises ReadTimeoutError after frame_timeout_s."""
    driver.inject(Fault.stall())
    with controller.reserve("acquisition") as reservation:
        with pytest.raises(ReadTimeoutError):
            reservation.read_lines(100, frame_timeout_s=0.5)
    assert not driver.acquiring


@pytest.mark.parametrize("n_lines", [0, -1, 524_289, 1.5, True, "100"])
def test_read_lines_rejects_invalid_requests(
    controller: SpectrometerController, n_lines: object
) -> None:
    """n_lines must be an integer from 1 to max_read_lines."""
    with controller.reserve("acquisition") as reservation:
        with pytest.raises(ReadRequestError):
            reservation.read_lines(n_lines)  # type: ignore[arg-type]


def test_max_read_lines_follows_the_budget(driver: SimulatedDriver) -> None:
    """max_read_lines = budget / (P · 2 B)."""
    with SpectrometerController(driver, max_read_bytes=2**30) as controller:
        info = controller.connect("sim")
        assert info.max_read_lines == 262_144
        with controller.reserve("acquisition") as reservation:
            assert reservation.max_read_lines == 262_144


# -- misuse, ring and closing ---------------------------------------------------------


def test_released_reservation_and_closed_stream(
    controller: SpectrometerController,
) -> None:
    """Using a released reservation or a closed stream is ReservationError."""
    reservation = controller.reserve("live_view", preemptible=True)
    stream = reservation.open_stream()
    with pytest.raises(ReservationError):
        reservation.open_stream()
    with pytest.raises(ReservationError):
        reservation.read_lines(100)
    stream.close()
    stream.close()  # idempotent
    with pytest.raises(ReservationError):
        stream.read_latest()
    reservation.release()
    for call in (
        reservation.open_stream,
        lambda: reservation.read_lines(100),
        lambda: reservation.apply_settings(FAST),
    ):
        with pytest.raises(ReservationError):
            call()


@pytest.mark.parametrize(
    ("profile", "line_time_us", "expected"),
    [
        (StreamProfile.LIVE, 25, 100),
        (StreamProfile.LIVE, 100, 25),
        (StreamProfile.LIVE, 65_535, 8),
        (StreamProfile.MEASUREMENT, 25, 2000),
        (StreamProfile.MEASUREMENT, 100, 500),
    ],
)
def test_ring_sizing(profile: StreamProfile, line_time_us: int, expected: int) -> None:
    """A7: the table of the SDS, with 409 600 B per block."""
    settings = SensorSettings(187, 255, 1, line_time_us)
    assert profile.buffer_frames(settings, L, L * 2048 * 2) == expected


def test_ring_budget_wins_over_the_minimum() -> None:
    """With huge blocks the budget caps the ring below the minimum."""
    blocks = StreamProfile.LIVE.buffer_frames(DEFAULT_SETTINGS, L, 32 * 2**20)
    assert blocks == 2


def test_trimmed_ring_is_reported(
    clock: VirtualClock, model: SimulationModel, caplog: pytest.LogCaptureFixture
) -> None:
    """A ring smaller than requested is logged and shown in hold_time_s."""
    driver = SimulatedDriver(model, clock=clock, max_buffer_frames=16)
    with SpectrometerController(driver) as controller:
        controller.connect("sim")
        with controller.reserve("acquisition") as reservation:
            with caplog.at_level(logging.WARNING):
                stream = reservation.open_stream(StreamProfile.MEASUREMENT)
            assert stream.buffer_frames == 16
            assert stream.hold_time_s == pytest.approx(16 * BLOCK)
            assert stream.status().buffer_frames == 16
            stream.close()
    assert any("16 bloques de 500" in r.getMessage() for r in caplog.records)


def test_buffer_s_overrides_the_profile(controller: SpectrometerController) -> None:
    """open_stream(buffer_s=…) changes the retention."""
    with controller.reserve("live_view", preemptible=True) as live:
        with live.open_stream(StreamProfile.LIVE, buffer_s=1.0) as stream:
            assert stream.buffer_frames == 100
            assert stream.hold_time_s == pytest.approx(1.0)


def test_disconnect_preempts_the_live_view(
    controller: SpectrometerController, recorder: Recorder
) -> None:
    """disconnect() uses an internal exclusive reservation."""
    box: list = []
    worker = Worker(lambda: live_loop(box, controller))
    wait_until(lambda: controller.owner == "live_view")
    controller.disconnect()
    assert worker.result() == "preempted"
    assert controller.state is State.DISCONNECTED
    assert controller.info is None
    assert recorder.values("on_owner")[-2:] == ["spectrometer", None]
    assert recorder.values("on_info")[-1] is None
    controller.disconnect()  # idempotent


def test_disconnect_with_a_measurement_is_busy(
    controller: SpectrometerController,
) -> None:
    """A non-preemptible owner blocks the disconnection."""
    with controller.reserve("acquisition"):
        with pytest.raises(SpectrometerBusyError):
            controller.disconnect(timeout_s=0.05)
    assert controller.state is State.CONNECTED


def test_shutdown_invalidates_a_stuck_reservation(
    controller: SpectrometerController, driver: SimulatedDriver
) -> None:
    """shutdown() waits, then invalidates the reservation and closes anyway."""
    reservation = controller.reserve("acquisition")
    stream = reservation.open_stream()
    controller.shutdown(timeout_s=0.05)
    assert controller.state is State.DISCONNECTED
    assert not reservation.active
    assert not driver.acquiring
    with pytest.raises(ReservationError):
        stream.read_latest()
    with pytest.raises(ReservationError):
        reservation.read_lines(100)
    reservation.release()
    with pytest.raises(NotConnectedError):
        controller.reserve("live_view", preemptible=True)
    with pytest.raises(RuntimeError):
        controller.connect("sim")


class ShutdownWhileConnecting(SimulatedDriver):
    """Simulator whose configure() lets a hook run, as another thread would."""

    hook = None

    def configure(self, current, target):  # noqa: ANN001, ANN201
        """Configure, then run the hook once."""
        applied = super().configure(current, target)
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        return applied


def test_shutdown_while_connecting_closes_the_device(
    clock: VirtualClock, model: SimulationModel
) -> None:
    """A shutdown() that arrives while connecting is honoured by connect()."""
    driver = ShutdownWhileConnecting(model, clock=clock)
    controller = SpectrometerController(driver)
    driver.hook = lambda: controller.shutdown(timeout_s=0.0)
    with pytest.raises(RuntimeError, match="shutdown"):
        controller.connect("sim")
    assert controller.state is State.DISCONNECTED
    assert not driver.scanning

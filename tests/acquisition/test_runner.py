"""MeasurementRunner on SimulatedDriver + VirtualClock: flow, faults, cancellation."""

import json
import math
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from hfoct.acquisition import (
    BackgroundOptions,
    ErrorPolicy,
    ExplicitLineTimes,
    FixedIntegration,
    FrequencyGrid,
    MeasurementConfig,
    MeasurementPhase,
    MeasurementRunner,
    MeasurementSetupError,
    RunStatus,
    SaveOptions,
    TakeStatus,
    check_rate,
    load_measurement,
)
from hfoct.processing import BackgroundReference, ProcessingError, Processor
from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    Fault,
    SensorSettings,
    SimulatedDriver,
    SimulationModel,
    SpectrometerController,
)
from tests.acquisition.conftest import Listener, quick_config

Make = Callable[..., MeasurementRunner]


def manifest(folder: Path | None) -> dict[str, Any]:
    """Read measurement.json."""
    assert folder is not None
    return json.loads((folder / "measurement.json").read_text(encoding="utf-8"))


def files(folder: Path | None) -> list[str]:
    """Names in takes/, partial files included."""
    assert folder is not None
    return sorted(p.name for p in (folder / "takes").iterdir())


# -- end to end ---------------------------------------------------------------------


def test_full_sweep_end_to_end(  # noqa: PLR0915
    make_runner: Make,
    controller: SpectrometerController,
    processor: Processor,
    listener: Listener,
    model: SimulationModel,
) -> None:
    """A sweep with backgrounds and peaks, read back with load_measurement."""
    config = MeasurementConfig(
        name="Barrido espejo",
        sweep=FrequencyGrid((100.0, 1000.0, 2000.0), (16.0,)),
        integration=FixedIntegration(20),
        repetitions=2,
        save=SaveOptions(spectra=True),
    )
    summary = make_runner().run(config, processor=processor)
    assert summary.status is RunStatus.COMPLETED
    assert summary.error is None
    assert [t.status for t in summary.takes] == [TakeStatus.OK] * 6
    assert summary.n_ok == 6
    assert summary.folder is not None
    assert summary.folder.name.endswith("_barrido-espejo")
    assert controller.owner is None
    assert controller.settings == DEFAULT_SETTINGS  # restored
    # Prompts to cover and uncover, around the background phase.
    assert [m.split()[0] for m in listener.values("ask")] == ["Tapa", "Destapa"]
    phases = listener.values("phase")
    assert phases[0] is MeasurementPhase.RESERVING
    assert MeasurementPhase.BACKGROUND in phases
    assert phases[-1] is MeasurementPhase.FINALIZING
    assert len(listener.values("take")) == 6
    # Size: estimated against real, within 1 %.
    assert summary.bytes_written == pytest.approx(
        summary.estimate.bytes_total, rel=0.01
    )

    m = load_measurement(summary.folder)
    assert m.status == "completed"
    assert m.n_takes == 6
    meta = m.meta
    assert meta["spectrometer"]["simulated"] is True
    assert meta["processing"]["config"]["background_mode"] == "reference"
    assert meta["processing"]["processing_version"] == 1
    assert len(meta["backgrounds"]) == 3
    assert meta["summary"]["n_ok"] == 6
    np.testing.assert_allclose(m.wavelength_nm, controller.info.wavelength_nm)

    pc_start = m.perf_counter_at_start_s
    step = float(np.diff(m.opd_nm[:2])[0])
    for i, take in enumerate(m.takes):
        attrs = take.attrs
        # Applied against requested.
        assert (
            attrs["line_time_us"]
            == {100: 625, 1000: 63, 2000: 31}[int(attrs["frequency_hz"])]
        )
        if attrs["frequency_hz"] == 1000:
            assert attrs["line_time_us_requested"] == pytest.approx(62.5)
            assert attrs["lines_per_period"] == pytest.approx(1e6 / 63_000)
        assert take.settings == SensorSettings(187, 255, 20, attrs["line_time_us"])
        assert attrs["n_lines"] == 400
        assert attrs["rate_ok"] is True
        assert attrs["observed_line_time_us"] == pytest.approx(attrs["line_time_us"])
        # Times relative to the start, with the applied ltm.
        times = take.line_times_s
        assert times is not None
        assert 0 < attrs["read_started_s"] < times[0] <= attrs["read_finished_s"]
        np.testing.assert_allclose(np.diff(times), attrs["line_time_us"] * 1e-6)
        # Peaks coherent with the OPD of the simulator.
        peaks = take.peak_opd_nm
        assert peaks is not None
        error = peaks - model.opd_nm(times + pc_start)
        assert np.abs(error).max() < step
        assert attrs["edge_peak_fraction"] == 0.0
        # One background per parameter combination.
        background = m.background(i)
        assert background is not None
        assert background.settings == take.settings
        assert m.processor(i).background is not None
        # The saved transform gives the saved peaks.
        spectra = take.spectra
        assert spectra is not None and spectra.dtype == np.float32
        assert spectra.shape == (400, m.opd_nm.size)
        np.testing.assert_array_equal(np.argmax(spectra, axis=1), take.peak_index)
    # Reprocessing from raw in a notebook gives the same peaks.
    redone = m.processor(2).peaks_from_lines(m.take(2).raw)
    np.testing.assert_allclose(redone.opd_nm, m.take(2).peak_opd_nm)
    log = (summary.folder / "measurement.log").read_text(encoding="utf-8")
    assert "Medición Barrido espejo" in log


def test_background_matching_restored_settings(
    make_runner: Make, processor: Processor
) -> None:
    """A captured background with the restored settings goes to the session."""
    config = quick_config(
        sweep=ExplicitLineTimes((100.0,)),
        integration=FixedIntegration(90),
        background=BackgroundOptions(capture=True),
    )
    summary = make_runner().run(config, processor=processor)
    assert summary.status is RunStatus.COMPLETED
    assert summary.session_background is not None
    assert summary.session_background.settings == DEFAULT_SETTINGS
    assert len(summary.backgrounds) == 1


def test_reuse_session_background(
    make_runner: Make, processor: Processor, listener: Listener
) -> None:
    """A matching session background is copied and not captured."""
    settings = SensorSettings(187, 255, 20, 100)
    session = BackgroundReference(
        counts=np.full(2048, 100.0),
        n_lines=500,
        settings=settings,
        camera_id="sim",
        captured_at="2026-12-01T00:00:00+00:00",
    )
    config = quick_config(background=BackgroundOptions(capture=True))
    summary = make_runner().run(config, processor=processor, background=session)
    assert summary.status is RunStatus.COMPLETED
    origins = [b["origin"] for b in manifest(summary.folder)["backgrounds"]]
    assert origins == ["session", "captured"]
    assert len(listener.values("ask")) == 2  # one capture is still needed


def test_without_processor_saves_raw_only(make_runner: Make) -> None:
    """Raw and times only; no processing section applied."""
    summary = make_runner().run(quick_config())
    assert summary.status is RunStatus.COMPLETED
    m = load_measurement(summary.folder)
    assert m.meta["processing"]["applied"] is False
    assert m.opd_nm is None
    assert set(m.take(0).datasets()) == {
        "raw",
        "line_times_s",
        "rate_obs_t_s",
        "rate_obs_lines",
    }
    assert m.take(0).attrs["processing_status"] == "none"
    assert m.take(0).attrs["background_key"] == -1


def test_gzip_and_no_raw(make_runner: Make, processor: Processor) -> None:
    """Compression with gzip works; without raw the peaks are still saved."""
    summary = make_runner().run(
        quick_config(save=SaveOptions(compression="gzip")), processor=processor
    )
    assert summary.status is RunStatus.COMPLETED
    raw = load_measurement(summary.folder).take(0).raw
    assert raw is not None and raw.shape == (200, 2048)
    summary = make_runner().run(
        quick_config(save=SaveOptions(raw=False, peaks=True)),
        processor=processor,
        confirm_no_raw=True,
    )
    take = load_measurement(summary.folder).take(0)
    assert take.raw is None
    assert take.peak_opd_nm is not None


def test_restore_settings_disabled(
    make_runner: Make, controller: SpectrometerController
) -> None:
    """With restore_settings=False the last settings stay."""
    make_runner().run(quick_config(restore_settings=False))
    assert controller.settings == SensorSettings(187, 255, 20, 200)


def test_settle_waits_on_the_clock(make_runner: Make) -> None:
    """settle_s is waited after each change of settings, on the virtual clock."""
    summary = make_runner().run(quick_config(settle_s=2.0))
    take_1 = load_measurement(summary.folder).take(1).attrs
    take_0 = load_measurement(summary.folder).take(0).attrs
    assert take_1["read_started_s"] - take_0["read_finished_s"] >= 2.0


# -- setup errors ---------------------------------------------------------------------


def test_setup_errors_create_no_folder(
    make_runner: Make,
    controller: SpectrometerController,
    data_root: Path,
    processor: Processor,
) -> None:
    """Plan errors, V11 and a busy device raise before creating anything."""
    runner = make_runner()
    with pytest.raises(MeasurementSetupError) as info:
        runner.run(quick_config(sweep=ExplicitLineTimes((22.0,))))
    assert [i.code for i in info.value.issues] == ["V1"]
    with pytest.raises(MeasurementSetupError, match="confirm"):
        runner.run(
            quick_config(save=SaveOptions(raw=False, peaks=True)), processor=processor
        )
    with controller.reserve("otro"), pytest.raises(MeasurementSetupError):
        runner.run(quick_config())
    assert controller.owner is None
    assert not data_root.exists() or not any(data_root.iterdir())


def test_cancel_before_start(
    make_runner: Make, controller: SpectrometerController
) -> None:
    """A cancel set before the reservation returns gives no folder."""
    cancel = threading.Event()
    cancel.set()
    summary = make_runner().run(quick_config(), cancel=cancel)
    assert summary.status is RunStatus.CANCELLED
    assert summary.folder is None
    assert controller.owner is None


# -- faults (A4) --------------------------------------------------------------------


def test_lost_lines_are_retried(make_runner: Make, driver: SimulatedDriver) -> None:
    """An overwrite gives LinesLostError once; the retry succeeds."""
    driver.inject(Fault.overwrite(1))
    summary = make_runner().run(quick_config())
    assert summary.status is RunStatus.COMPLETED
    assert summary.takes[0].attempts == 2
    assert summary.takes[0].status is TakeStatus.OK
    assert any("LinesLostError" in w for w in summary.warnings)
    attrs = load_measurement(summary.folder).take(0).attrs
    assert attrs["attempts"] == 2


def test_lost_lines_accepted(make_runner: Make, driver: SimulatedDriver) -> None:
    """With accept_lost_lines the take keeps its gap and says so."""
    driver.inject(Fault.overwrite(1))
    summary = make_runner().run(
        quick_config(errors=ErrorPolicy(accept_lost_lines=True))
    )
    take = summary.takes[0]
    assert take.status is TakeStatus.OK_WITH_LOSS
    assert take.lost_lines == 100
    saved = load_measurement(summary.folder).take(0)
    times = saved.line_times_s
    assert times is not None and times.size == 200
    # The first block was lost: the times start one block later.
    assert times[0] - saved.attrs["read_started_s"] == pytest.approx(101 * 100e-6)
    assert saved.attrs["status"] == "ok_with_loss"


def test_rejected_command_is_retried(
    make_runner: Make, driver: SimulatedDriver
) -> None:
    """A CommandRejectedError in apply_settings is retried."""
    driver.inject(Fault.command_err(1))
    summary = make_runner().run(quick_config())
    assert summary.status is RunStatus.COMPLETED
    assert summary.takes[0].attempts == 2


def test_timeouts_skip_the_take(
    make_runner: Make,
    driver: SimulatedDriver,
    listener: Listener,
    clock: Any,  # noqa: ANN401
) -> None:
    """A stalled grabber times out every attempt; the take is skipped."""
    driver.inject(Fault.stall())
    listener.on_take_hook = lambda result: driver.clear_faults()
    start = clock.now()
    summary = make_runner().run(quick_config())
    assert summary.status is RunStatus.COMPLETED
    assert [t.status for t in summary.takes] == [TakeStatus.SKIPPED, TakeStatus.OK]
    assert summary.takes[0].attempts == 3
    assert "ReadTimeoutError" in (summary.takes[0].error or "")
    assert summary.n_skipped == 1
    # 3 timeouts of 1 s and 2 waits of 0.5 s, on the virtual clock.
    assert clock.now() - start >= 4.0
    m = load_measurement(summary.folder)
    assert m.n_takes == 1
    assert m.take(0).index == 1
    entries = manifest(summary.folder)["takes"]
    assert [e["status"] for e in entries] == ["skipped", "ok"]
    assert entries[0]["file"] is None


def test_timeouts_abort(make_runner: Make, driver: SimulatedDriver) -> None:
    """after_retries="abort" ends the measurement."""
    driver.inject(Fault.stall())
    summary = make_runner().run(
        quick_config(errors=ErrorPolicy(retries=1, after_retries="abort"))
    )
    assert summary.status is RunStatus.ABORTED
    assert [t.status for t in summary.takes] == [TakeStatus.SKIPPED]
    assert manifest(summary.folder)["status"] == "aborted"
    driver.clear_faults()


def test_communication_error_aborts(
    make_runner: Make, driver: SimulatedDriver, controller: SpectrometerController
) -> None:
    """A serial timeout is not retried: the device is in an uncertain state."""
    driver.inject(Fault.serial_timeout(1))
    summary = make_runner().run(quick_config())
    assert summary.status is RunStatus.ABORTED
    assert summary.takes[0].status is TakeStatus.FAILED
    assert summary.takes[0].attempts == 1
    assert "CommunicationError" in (summary.error or "")
    assert controller.owner is None


def test_processing_failure_keeps_raw(
    make_runner: Make, processor: Processor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ProcessingError saves the raw signal and marks the take."""

    def fail(*args: object, **kwargs: object) -> None:
        msg = "falla simulada"
        raise ProcessingError(msg)

    monkeypatch.setattr(Processor, "peaks_from_lines", fail)
    summary = make_runner().run(quick_config(save=SaveOptions()), processor=processor)
    assert summary.status is RunStatus.COMPLETED
    assert {t.status for t in summary.takes} == {TakeStatus.PROCESSING_FAILED}
    take = load_measurement(summary.folder).take(0)
    assert take.raw is not None
    assert take.peak_opd_nm is None
    assert take.attrs["processing_status"] == "failed"
    assert "falla simulada" in take.attrs["processing_error"]


# -- cancellation and stop ------------------------------------------------------------


def test_stop_after_take(make_runner: Make, listener: Listener) -> None:
    """Setting stop ends after the take in progress, which is saved."""
    stop = threading.Event()
    listener.on_take_hook = lambda result: stop.set()
    summary = make_runner().run(quick_config(), stop=stop)
    assert summary.status is RunStatus.STOPPED
    assert summary.n_ok == 1
    assert manifest(summary.folder)["status"] == "stopped"


def test_cancel_during_read(
    make_runner: Make, listener: Listener, controller: SpectrometerController
) -> None:
    """A cancel during a read discards that take; the previous ones stay."""
    cancel = threading.Event()

    def hook(progress: Any) -> None:  # noqa: ANN401
        if progress.take_index == 1:
            cancel.set()

    listener.on_progress_hook = hook
    summary = make_runner().run(quick_config(), cancel=cancel)
    assert summary.status is RunStatus.CANCELLED
    assert [t.index for t in summary.takes] == [0]
    assert files(summary.folder) == ["t00000.h5"]  # no partial left
    assert controller.owner is None
    assert controller.settings == DEFAULT_SETTINGS
    assert load_measurement(summary.folder).status == "cancelled"


def test_cancel_at_background_prompt(
    make_runner: Make, driver: SimulatedDriver, processor: Processor
) -> None:
    """Answering no to the background prompt cancels, without takes."""
    runner = make_runner(listener=Listener(driver, answer=False))
    summary = runner.run(
        quick_config(background=BackgroundOptions(capture=True)), processor=processor
    )
    assert summary.status is RunStatus.CANCELLED
    assert summary.takes == ()


def test_keyboard_interrupt_closes_the_manifest(
    make_runner: Make, listener: Listener, controller: SpectrometerController
) -> None:
    """Ctrl+C: the manifest is closed as cancelled and the exception re-raised."""

    def interrupt(result: object) -> None:
        raise KeyboardInterrupt

    listener.on_take_hook = interrupt
    runner = make_runner()
    with pytest.raises(KeyboardInterrupt):
        runner.run(quick_config())
    (folder,) = runner.data_root.iterdir()
    assert manifest(folder)["status"] == "cancelled"
    assert controller.owner is None


# -- rate check (A7) ------------------------------------------------------------------


def test_rate_check() -> None:
    """Nominal, ×2.0 and ×0.1 rates, and too few observations."""
    lines = np.arange(100, 2100, 100)
    nominal = 5.0 + lines * 100e-6
    ok = check_rate(nominal, lines, 100, 0.01)
    assert ok.rate_ok
    assert ok.observed_line_time_us == pytest.approx(100.0)
    jitter = nominal + np.tile([0.003, 0.0], 10)
    assert check_rate(jitter, lines, 100, 0.01).rate_ok  # latency below 5 ms
    slow = check_rate(5.0 + lines * 200e-6, lines, 100, 0.01)
    assert not slow.rate_ok
    assert slow.observed_line_time_us == pytest.approx(200.0)
    fast = check_rate(5.0 + lines * 10e-6, lines * 10, 100, 0.01)
    assert not fast.rate_ok
    single = check_rate([1.0], [100], 100, 0.01)
    assert single.rate_ok
    assert math.isnan(single.observed_line_time_us)

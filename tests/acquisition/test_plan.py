"""Plan: codes V1–V19 and the estimates of A3 against hand calculations."""

import dataclasses
from pathlib import Path

import numpy as np
import pytest

from hfoct.acquisition import (
    BackgroundOptions,
    CostModel,
    ExplicitLineTimes,
    FixedIntegration,
    FixedLines,
    FixedPeriods,
    FrequencyGrid,
    LineTimeMinus,
    MeasurementConfig,
    MeasurementPlan,
    PlanContext,
    SaveOptions,
    plan_measurement,
)
from hfoct.acquisition.plan import background_lines, is_in_onedrive
from hfoct.processing import BackgroundReference, ProcessingConfig, Processor
from hfoct.spectrometer import DEFAULT_SETTINGS, SensorSettings, SpectrometerInfo
from hfoct.spectrometer.calibration import default_calibration

N_PIXELS = 2048


@pytest.fixture(scope="module")
def info() -> SpectrometerInfo:
    """A simulated device description."""
    calibration = default_calibration()
    wavelength = np.polynomial.polynomial.polyval(
        np.arange(N_PIXELS, dtype=np.float64), calibration.coefficients_nm
    )
    return SpectrometerInfo(
        camera_id="sim",
        model="Cobra (simulado)",
        n_pixels=N_PIXELS,
        wavelength_nm=wavelength,
        calibration=calibration.coefficients_nm,
        calibration_source="prueba",
        calibration_date=None,
        lines_per_frame=100,
        bits_per_pixel=12,
        grabber_serial=None,
        max_read_lines=524_288,
    )


@pytest.fixture(scope="module")
def processor(info: SpectrometerInfo) -> Processor:
    """Default processing."""
    return Processor(info.wavelength_nm, ProcessingConfig())


def config(**overrides: object) -> MeasurementConfig:
    """A small valid configuration."""
    values: dict[str, object] = {
        "sweep": ExplicitLineTimes((100.0,)),
        "integration": FixedIntegration(20),
    }
    values.update(overrides)
    return MeasurementConfig(**values)  # type: ignore[arg-type]


def plan(
    cfg: MeasurementConfig,
    info: SpectrometerInfo | None,
    processor: Processor | None = None,
    **context: object,
) -> MeasurementPlan:
    """Plan with a device and, optionally, a processor."""
    return plan_measurement(
        cfg,
        PlanContext(info=info, processor=processor, **context),  # type: ignore[arg-type]
    )


def codes(p: MeasurementPlan) -> set[tuple[str, str]]:
    """``(code, severity)`` of every issue."""
    return {(i.code, i.severity) for i in p.issues}


def test_clean_plan(info: SpectrometerInfo, processor: Processor) -> None:
    """A plain configuration has no issues and is not provisional."""
    p = plan(config(), info, processor)
    assert p.ok
    assert p.issues == ()
    assert not p.provisional
    assert p.effective_background_mode == "reference"
    assert p.background_origins == ("captured",)


def test_v1_out_of_range(info: SpectrometerInfo, processor: Processor) -> None:
    """22 µs and 1 Hz × 4 (250 000 µs) are errors, never clipped."""
    p = plan(config(sweep=ExplicitLineTimes((22.0, 100.0))), info, processor)
    issue = p.issue("V1")
    assert issue is not None and issue.is_error
    assert issue.takes == (0,)
    assert p.points[0].settings is None
    p = plan(config(sweep=FrequencyGrid((1.0,), (4.0,))), info, processor)
    issue = p.issue("V1")
    assert issue is not None
    assert "15.26" in issue.message
    assert not p.ok


def test_v2_rounding(info: SpectrometerInfo, processor: Processor) -> None:
    """Rounding warns with the largest relative error."""
    p = plan(config(sweep=ExplicitLineTimes((62.5, 100.0))), info, processor)
    issue = p.issue("V2")
    assert issue is not None and not issue.is_error
    assert issue.takes == (0,)
    assert "0.80%" in issue.message


def test_v4_invalid_and_capped_integration(
    info: SpectrometerInfo, processor: Processor
) -> None:
    """An int above ltm − 2 is an error; a cap gives a warning."""
    p = plan(config(integration=FixedIntegration(99)), info, processor)
    assert ("V4", "error") in codes(p)
    p = plan(
        config(sweep=ExplicitLineTimes((40_000.0,)), integration=LineTimeMinus(2)),
        info,
        processor,
    )
    assert ("V4", "error") in codes(p)  # 39 998 > 32 767 without cap
    p = plan(
        config(
            sweep=ExplicitLineTimes((40_000.0,)),
            integration=LineTimeMinus(2, cap_us=30_000),
        ),
        info,
        processor,
    )
    assert codes(p) >= {("V4", "warning")}
    assert p.ok
    assert p.points[0].integration_time_us == 30_000


def test_v5_v6_lengths(info: SpectrometerInfo, processor: Processor) -> None:
    """Rounding up to blocks warns; more than max_read_lines is an error."""
    p = plan(config(length=FixedLines(450)), info, processor)
    assert ("V5", "warning") in codes(p)
    p = plan(config(length=FixedLines(1000)), info, processor, max_read_lines=900)
    assert ("V6", "error") in codes(p)
    assert p.max_read_lines == 900


def test_v7_periods_with_a_list(info: SpectrometerInfo, processor: Processor) -> None:
    """FixedPeriods needs a frequency grid."""
    p = plan(config(length=FixedPeriods(10)), info, processor)
    assert ("V7", "error") in codes(p)


def test_v8_undersampling_and_duplicates(
    info: SpectrometerInfo, processor: Processor
) -> None:
    """Fewer than 2 effective lines per period; duplicated points."""
    p = plan(config(sweep=FrequencyGrid((100.0,), (1.5,))), info, processor)
    assert ("V8", "warning") in codes(p)
    p = plan(config(sweep=ExplicitLineTimes((100.0, 100.2))), info, processor)
    assert ("V8", "warning") in codes(p)
    assert p.ok


def test_v9_peaks_without_background(info: SpectrometerInfo) -> None:
    """Peaks with effective mode "none" warn."""
    processor = Processor(info.wavelength_nm, ProcessingConfig())
    p = plan(config(background=BackgroundOptions(capture=False)), info, processor)
    assert p.effective_background_mode == "none"
    assert ("V9", "warning") in codes(p)


def test_v10_stale_session_background(info: SpectrometerInfo) -> None:
    """Without capture, takes not matching the session background warn."""
    settings = SensorSettings(187, 255, 20, 100)
    background = BackgroundReference(
        counts=np.full(N_PIXELS, 100.0),
        n_lines=500,
        settings=settings,
        camera_id="sim",
        captured_at="2026-12-01T00:00:00+00:00",
    )
    processor = Processor(
        info.wavelength_nm, ProcessingConfig(background_mode="reference"), background
    )
    p = plan(
        config(
            sweep=ExplicitLineTimes((100.0, 200.0)),
            background=BackgroundOptions(capture=False),
        ),
        info,
        processor,
    )
    issue = p.issue("V10")
    assert issue is not None
    assert issue.takes == (1,)
    assert p.background_origins == ("session",)
    assert {pt.background_key for pt in p.points} == {0}


def test_reuse_session_background(info: SpectrometerInfo) -> None:
    """With capture, a matching session background is copied, not captured."""
    background = BackgroundReference(
        counts=np.full(N_PIXELS, 100.0),
        n_lines=500,
        settings=SensorSettings(187, 255, 20, 100),
        camera_id="sim",
        captured_at="2026-12-01T00:00:00+00:00",
    )
    p = plan(
        config(sweep=ExplicitLineTimes((100.0, 200.0))),
        info,
        None,
        background=background,
        current_settings=DEFAULT_SETTINGS,
    )
    assert p.background_origins == ("session", "captured")


def test_v11_without_raw(info: SpectrometerInfo, processor: Processor) -> None:
    """Without raw: confirmation (warning); without any signal: error."""
    p = plan(config(save=SaveOptions(raw=False)), info, processor)
    assert ("V11", "warning") in codes(p)
    assert p.ok
    p = plan(config(save=SaveOptions(raw=False, peaks=False)), info, processor)
    assert ("V11", "error") in codes(p)


def test_v12_large_transform(info: SpectrometerInfo) -> None:
    """A transform larger than 4 times the raw signal warns with the factor."""
    processor = Processor(info.wavelength_nm, ProcessingConfig(length_opd=18_000))
    p = plan(
        config(save=SaveOptions(spectra=True, spectra_dtype="float64")),
        info,
        processor,
    )
    issue = p.issue("V12")
    assert issue is not None
    assert "35.2" in issue.message


@pytest.mark.parametrize("timing", ["after_measurement", "inline", "auto"])
def test_v13_timing_of_deliverable_2(
    info: SpectrometerInfo, processor: Processor, timing: str
) -> None:
    """Only after_take exists in deliverable 1."""
    p = plan(config(processing_timing=timing), info, processor)
    assert ("V13", "error") in codes(p)


def test_v14_bit_depth(info: SpectrometerInfo, processor: Processor) -> None:
    """12, 11 and 10 bit in one sweep warn."""
    p = plan(config(sweep=ExplicitLineTimes((100.0, 60.0, 30.0))), info, processor)
    issue = p.issue("V14")
    assert issue is not None
    assert "12, 11, 10" in issue.message


def test_v15_disk(info: SpectrometerInfo, processor: Processor) -> None:
    """Below 1.1 × the estimate is an error; below 2 × a warning."""
    total = plan(config(), info, processor).estimate.bytes_total
    p = plan(config(), info, processor, free_disk_bytes=total)
    assert ("V15", "error") in codes(p)
    p = plan(config(), info, processor, free_disk_bytes=int(1.5 * total))
    assert ("V15", "warning") in codes(p)
    p = plan(config(), info, processor, free_disk_bytes=3 * total)
    assert p.issue("V15") is None


def test_v16_onedrive(
    info: SpectrometerInfo,
    processor: Processor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A data folder under OneDrive warns."""
    monkeypatch.setenv("OneDrive", str(tmp_path / "Nube"))
    assert is_in_onedrive(tmp_path / "Nube" / "datos")
    assert is_in_onedrive(Path("C:/Users/x/OneDrive - Facultad/datos"))
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(variable, raising=False)
    assert not is_in_onedrive(tmp_path / "datos")
    p = plan(config(), info, processor, data_root=Path("C:/OneDrive/datos"))
    assert ("V16", "warning") in codes(p)


def test_v17_processing(info: SpectrometerInfo) -> None:
    """Peaks without processor are an error; band warnings are copied."""
    p = plan(config(), info, None)
    assert ("V17", "error") in codes(p)
    assert plan(config(save=SaveOptions(peaks=False)), info, None).ok
    narrow = Processor(
        info.wavelength_nm, ProcessingConfig(min_opd_nm=1_000.0, length_opd=16)
    )
    p = plan(config(), info, narrow)
    assert ("V17", "warning") in codes(p)
    assert p.ok


def test_v18_long_measurement(info: SpectrometerInfo, processor: Processor) -> None:
    """More than one hour warns."""
    p = plan(
        config(sweep=ExplicitLineTimes((65_000.0,)), length=FixedLines(60_000)),
        info,
        processor,
    )
    assert ("V18", "warning") in codes(p)


def test_v19_provisional(processor: Processor) -> None:
    """Without a device the plan is provisional, with L = 100 and P = 2048."""
    p = plan(config(), None, processor)
    assert p.provisional
    assert ("V19", "warning") in codes(p)
    assert p.lines_per_frame == 100
    assert p.n_pixels == N_PIXELS


def test_background_lines() -> None:
    """n_ref = max(L, ceil_L(min(lines, ceil(max_duration / ltm))))."""
    slow = SensorSettings(0, 0, 1, 62_500)
    fast = SensorSettings(0, 0, 1, 25)
    assert background_lines(slow, 500, 2.0, 100) == 100  # 32 lines → one block
    assert background_lines(fast, 500, 2.0, 100) == 500
    assert background_lines(fast, 450, 2.0, 100) == 500


def test_estimate_by_hand(info: SpectrometerInfo, processor: Processor) -> None:
    """Every term of A3 for two points of 400 lines, peaks and backgrounds."""
    cost = CostModel()
    cfg = config(sweep=ExplicitLineTimes((100.0, 200.0)))
    p = plan(cfg, info, processor, current_settings=DEFAULT_SETTINGS, cost=cost)
    e = p.estimate
    length_opd = processor.length_opd
    # Backgrounds: 500 lines at 100 µs and 500 at 200 µs.
    background_s = 2 * (cost.apply_s + cost.stream_start_s) + 0.05 + 0.10
    assert e.background_s == pytest.approx(background_s)
    read_s = 0.04 + 0.08
    assert e.read_s == pytest.approx(read_s)
    # After the backgrounds the device is at the second settings: the first
    # take applies again, the second too.
    assert e.overhead_s == pytest.approx(2 * (cost.apply_s + cost.stream_start_s))
    a, b = cost.proc_ms_per_100
    assert e.processing_s == pytest.approx(2 * 4 * (a + b * length_opd) / 1000)
    raw = 2 * 400 * N_PIXELS * 2
    peaks = 2 * 20 * 400
    times = 2 * (8 * 400 + 16 * 4)
    background = 2 * (8 * N_PIXELS + 2 * N_PIXELS * 500)
    overhead = 2 * 16_000 + 16_000 + 50_000 + 2 * 600
    assert e.bytes_by_kind == {
        "raw": raw,
        "spectra": 0,
        "peaks": peaks,
        "times": times,
        "background": background,
        "overhead": overhead,
    }
    assert e.bytes_total == raw + peaks + times + background + overhead
    write_s = (raw + peaks + times + 2 * 16_000 + background) / 200e6
    assert e.write_s == pytest.approx(write_s)
    assert e.duration_s == pytest.approx(
        background_s + read_s + e.overhead_s + e.processing_s + write_s
    )
    assert sum(e.take_duration_s) == pytest.approx(
        read_s + e.overhead_s + e.processing_s + write_s - background / 200e6
    )


def test_estimate_gzip(info: SpectrometerInfo, processor: Processor) -> None:
    """Compression scales the raw bytes by 0.53 and adds the compression time."""
    plain = plan(config(), info, processor).estimate
    cfg = config(save=SaveOptions(compression="gzip"))
    zipped = plan(cfg, info, processor).estimate
    assert zipped.bytes_by_kind["raw"] == round(400 * N_PIXELS * 2 * 0.53)
    extra = 400 * N_PIXELS * 2 / 175e6
    saved = (plain.bytes_by_kind["raw"] - zipped.bytes_by_kind["raw"]) / 200e6
    assert zipped.write_s == pytest.approx(plain.write_s + extra - saved)


def test_sds_example_estimate(info: SpectrometerInfo) -> None:
    """The example of A3: ≈ 54 s and ≈ 45 MB."""
    processor = Processor(info.wavelength_nm, ProcessingConfig(length_opd=2048))
    frequencies = (1, 5, 10, 20, 50, 100, 500, 750, 1000, 1250, 1500, 1750, 2000)
    cfg = MeasurementConfig(
        sweep=FrequencyGrid(tuple(float(f) for f in frequencies), (16.0,))
    )
    e = plan(cfg, info, processor).estimate
    assert e.read_s == pytest.approx(34.7, abs=0.1)
    # 14.0 s of reading (5700 lines) plus 13 applies and stream starts, which
    # the SDS counts under "cambios de parámetros".
    assert e.background_s == pytest.approx(14.0 + 13 * 0.115, abs=0.2)
    assert e.duration_s == pytest.approx(54, abs=1.5)
    assert e.bytes_by_kind["raw"] == pytest.approx(21.3e6, rel=0.01)
    assert e.bytes_total == pytest.approx(45e6, rel=0.03)


def test_plan_to_dict(info: SpectrometerInfo, processor: Processor) -> None:
    """The part of the plan saved in the manifest."""
    p = plan(config(sweep=ExplicitLineTimes((62.5,))), info, processor)
    data = p.to_dict()
    assert data["n_takes"] == 1
    assert data["issues"][0]["code"] == "V2"
    assert set(data["estimate"]) >= {"duration_s", "bytes_total", "bytes_by_kind"}


def test_cost_model_round_trip() -> None:
    """CostModel to_dict/from_dict, and invalid values."""
    cost = CostModel(apply_s=0.05, proc_ms_per_100=(10, 0.01))
    assert CostModel.from_dict(cost.to_dict()) == cost
    with pytest.raises(ValueError, match="desconocidas"):
        CostModel.from_dict({"speed": 1})
    with pytest.raises(ValueError, match="> 0"):
        CostModel(write_mb_s=0)
    assert dataclasses.asdict(cost)["proc_ms_per_100"] == (10.0, 0.01)

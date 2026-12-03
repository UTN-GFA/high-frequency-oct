"""Configuration: expansion, rounding, rules, to_dict/from_dict and presets."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from hfoct.acquisition import (
    AcquisitionPreferences,
    BackgroundOptions,
    CostModel,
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
    MeasurementConfigError,
    PlanContext,
    PresetError,
    SaveOptions,
    list_presets,
    load_preset,
    plan_measurement,
    save_preset,
)
from hfoct.acquisition.plan import round_line_time
from hfoct.processing import ProcessingConfig, Processor
from hfoct.spectrometer.calibration import default_calibration

SCRIPTS_PRESETS = Path(__file__).resolve().parents[2] / "scripts" / "presets"

# Sweep of frequency_analysis_2.py: 16 lines per period, 400 lines per take.
SDS_FREQUENCIES = (1, 5, 10, 20, 50, 100, 500, 750, 1000, 1250, 1500, 1750, 2000)


def sds_config(**overrides: object) -> MeasurementConfig:
    """The example config of the SDS."""
    values: dict[str, object] = {
        "name": "barrido-espejo",
        "description": "Espejo en parlante",
        "sweep": FrequencyGrid(tuple(float(f) for f in SDS_FREQUENCIES), (16.0,)),
    }
    values.update(overrides)
    return MeasurementConfig(**values)  # type: ignore[arg-type]


# -- A1: rounding and expansion ----------------------------------------------------


@pytest.mark.parametrize(
    ("requested", "nearest", "down", "up"),
    [
        (62.5, 63, 62, 63),  # tie goes to the larger ltm
        (83.333, 83, 83, 84),
        (35.714, 36, 35, 36),
        (31.25, 31, 31, 32),
        (50.0, 50, 50, 50),
        (50.0000000001, 50, 50, 50),  # float noise is not a rounding
        (49.9999999999, 50, 50, 50),
    ],
)
def test_round_line_time(requested: float, nearest: int, down: int, up: int) -> None:
    """``nearest`` is ``floor(x + 0.5)``; float noise never moves 1 µs."""
    assert round_line_time(requested, "nearest") == nearest
    assert round_line_time(requested, "down") == down
    assert round_line_time(requested, "up") == up


def test_expansion_matches_the_table_of_a1() -> None:
    """Applied ltm, effective lpp and bit depth of the A1 example."""
    plan = plan_measurement(sds_config())
    by_f = {p.frequency_hz: p for p in plan.points}
    expected = {
        500: (125, 12),
        750: (83, 11),
        1000: (63, 11),
        1250: (50, 11),
        1500: (42, 11),
        1750: (36, 10),
        2000: (31, 10),
    }
    for frequency, (ltm, bit) in expected.items():
        point = by_f[frequency]
        assert point.settings is not None
        assert point.settings.line_time_us == ltm
        assert point.settings.bit_depth == bit
        assert point.lines_per_period == pytest.approx(1e6 / (frequency * ltm))
    assert by_f[1000].line_time_us_requested == pytest.approx(62.5)
    assert by_f[1].line_time_us == 62_500
    assert [p.index for p in plan.points] == list(range(len(SDS_FREQUENCIES)))


def test_frequency_outside_lpp_inside() -> None:
    """Points go frequency by frequency, lpp inside."""
    plan = plan_measurement(
        MeasurementConfig(sweep=FrequencyGrid((100.0, 200.0), (8.0, 16.0)))
    )
    pairs = [(p.frequency_hz, p.lines_per_period_requested) for p in plan.points]
    assert pairs == [(100.0, 8.0), (100.0, 16.0), (200.0, 8.0), (200.0, 16.0)]


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("consecutive", [(0, 0), (0, 1), (1, 0), (1, 1)]),
        ("interleaved", [(0, 0), (1, 0), (0, 1), (1, 1)]),
    ],
)
def test_take_order(order: str, expected: list[tuple[int, int]]) -> None:
    """Repetitions together or the whole sweep repeated."""
    plan = plan_measurement(
        MeasurementConfig(
            sweep=ExplicitLineTimes((100.0, 200.0)), repetitions=2, order=order
        )
    )
    assert [(t.point.index, t.repetition) for t in plan.takes] == expected
    assert [t.index for t in plan.takes] == [0, 1, 2, 3]


@pytest.mark.parametrize(
    ("rule", "ltm", "expected"),
    [
        (FixedIntegration(7), 100, 7),
        (LineTimeMinus(3), 100, 97),
        (LineTimeMinus(2, cap_us=50), 100, 50),
        (FractionOfLineTime(0.5), 63, 31),
        (FractionOfLineTime(0.29), 100, 29),  # 0.29·100 = 28.999… in float
        (FractionOfLineTime(0.9, cap_us=40), 100, 40),
    ],
)
def test_integration_rules(rule: object, ltm: int, expected: int) -> None:
    """Each integration rule gives the documented ``int``."""
    plan = plan_measurement(
        MeasurementConfig(sweep=ExplicitLineTimes((float(ltm),)), integration=rule)  # type: ignore[arg-type]
    )
    assert plan.points[0].integration_time_us == expected


@pytest.mark.parametrize(
    ("length", "ltm", "frequency", "requested", "n_lines"),
    [
        (FixedLines(400), 100, None, 400, 400),
        (FixedLines(450), 100, None, 450, 500),
        (FixedDuration(10.0), 25, None, 400_000, 400_000),  # not 400 100 (float)
        (FixedDuration(0.01), 63, None, 159, 200),
        (FixedPeriods(25), 63, 1000.0, 397, 400),
    ],
)
def test_length_rules(  # noqa: PLR0913
    length: object,
    ltm: int,
    frequency: float | None,
    requested: int,
    n_lines: int,
) -> None:
    """Integer arithmetic and rounding up to whole blocks of 100."""
    if frequency is None:
        sweep: object = ExplicitLineTimes((float(ltm),))
    else:
        sweep = FrequencyGrid((frequency,), (1e6 / (frequency * ltm),))
    plan = plan_measurement(
        MeasurementConfig(sweep=sweep, length=length, integration=FixedIntegration(1))  # type: ignore[arg-type]
    )
    point = plan.points[0]
    assert point.n_lines_requested == requested
    assert point.n_lines == n_lines


# -- field validation --------------------------------------------------------------


@pytest.mark.parametrize(
    ("build", "field", "code"),
    [
        (lambda: ExplicitLineTimes(()), "line_times_us", "V7"),
        (lambda: ExplicitLineTimes((100.0, math.nan)), "line_times_us", "V7"),
        (lambda: ExplicitLineTimes((-1.0,)), "line_times_us", "V7"),
        (lambda: FrequencyGrid((100.0,), ()), "lines_per_period", "V7"),
        (lambda: FrequencyGrid((0.0,), (16.0,)), "frequencies_hz", "V7"),
        (lambda: FixedIntegration(0), "integration_time_us", "CFG"),
        (lambda: FixedIntegration(40_000), "integration_time_us", "CFG"),
        (lambda: LineTimeMinus(1), "margin_us", "CFG"),
        (lambda: FractionOfLineTime(1.0), "fraction", "CFG"),
        (lambda: FixedLines(0), "n_lines", "CFG"),
        (lambda: FixedDuration(0.0), "duration_s", "CFG"),
        (lambda: FixedPeriods(math.inf), "periods", "CFG"),
        (lambda: SaveOptions(spectra_dtype="float16"), "spectra_dtype", "CFG"),
        (lambda: SaveOptions(compression="lzf"), "compression", "CFG"),
        (lambda: BackgroundOptions(lines=0), "lines", "CFG"),
        (lambda: ErrorPolicy(after_retries="ignore"), "after_retries", "CFG"),
        (lambda: ErrorPolicy(retries=-1), "retries", "CFG"),
        (lambda: sds_config(name=""), "name", "CFG"),
        (lambda: sds_config(name="x" * 61), "name", "CFG"),
        (lambda: sds_config(repetitions=0), "repetitions", "CFG"),
        (lambda: sds_config(repetitions=1001), "repetitions", "CFG"),
        (lambda: sds_config(order="random"), "order", "CFG"),
        (lambda: sds_config(gain=256), "gain", "CFG"),
        (lambda: sds_config(settle_s=61.0), "settle_s", "CFG"),
        (
            lambda: sds_config(line_time_rounding="truncate"),
            "line_time_rounding",
            "CFG",
        ),
        (lambda: sds_config(processing_timing="never"), "processing_timing", "CFG"),
        (lambda: sds_config(rate_tolerance=1.0), "rate_tolerance", "CFG"),
        (lambda: sds_config(restore_settings="yes"), "restore_settings", "CFG"),
        (lambda: sds_config(sweep=[100.0]), "sweep", "CFG"),
    ],
)
def test_invalid_fields(build: object, field: str, code: str) -> None:
    """Invalid fields raise MeasurementConfigError with the issue to mark."""
    with pytest.raises(MeasurementConfigError) as info:
        build()  # type: ignore[operator]
    (issue,) = info.value.issues
    assert issue.field == field
    assert issue.code == code
    assert issue.is_error


def test_numbers_are_normalized() -> None:
    """Integers and floats compare equal after validation."""
    a = ExplicitLineTimes((100, 200))  # type: ignore[arg-type]
    assert a == ExplicitLineTimes((100.0, 200.0))
    assert FixedIntegration(5.0) == FixedIntegration(5)  # type: ignore[arg-type]


# -- to_dict / from_dict -------------------------------------------------------------


def test_to_dict_matches_the_sds_example() -> None:
    """The keys and kinds of the SDS example JSON."""
    data = sds_config().to_dict()
    assert data["sweep"] == {
        "kind": "frequency_grid",
        "frequencies_hz": [float(f) for f in SDS_FREQUENCIES],
        "lines_per_period": [16.0],
    }
    assert data["integration"] == {"kind": "fixed", "integration_time_us": 1}
    assert data["length"] == {"kind": "lines", "n_lines": 400}
    assert data["errors"] == {
        "retries": 2,
        "retry_delay_s": 1.0,
        "after_retries": "skip",
        "accept_lost_lines": False,
    }
    assert list(data) == [
        "name",
        "description",
        "operator",
        "sweep",
        "line_time_rounding",
        "integration",
        "length",
        "repetitions",
        "order",
        "gain",
        "offset",
        "settle_s",
        "save",
        "processing_timing",
        "background",
        "errors",
        "rate_tolerance",
        "restore_settings",
    ]
    json.dumps(data)


@pytest.mark.parametrize(
    "config",
    [
        sds_config(),
        MeasurementConfig(
            name="otra",
            sweep=ExplicitLineTimes((25.0, 1000.5)),
            line_time_rounding="up",
            integration=LineTimeMinus(3, cap_us=500),
            length=FixedDuration(0.5),
            repetitions=3,
            order="interleaved",
            gain=10,
            offset=20,
            settle_s=0.5,
            save=SaveOptions(raw=False, spectra=True, compression="gzip", gzip_level=4),
            background=BackgroundOptions(capture=False, lines=300),
            errors=ErrorPolicy(retries=0, after_retries="abort"),
            rate_tolerance=0.05,
            restore_settings=False,
        ),
        sds_config(integration=FractionOfLineTime(0.4), length=FixedPeriods(2.5)),
    ],
)
def test_round_trip(config: MeasurementConfig) -> None:
    """to_dict → JSON → from_dict gives back an equal configuration."""
    data = json.loads(json.dumps(config.to_dict()))
    assert MeasurementConfig.from_dict(data) == config


def test_from_dict_defaults_and_errors() -> None:
    """Missing keys take defaults; unknown keys and bad kinds are errors."""
    config = MeasurementConfig.from_dict(
        {"sweep": {"kind": "explicit", "line_times_us": [100]}}
    )
    assert config.length == FixedLines(400)
    with pytest.raises(MeasurementConfigError, match="desconocidas"):
        MeasurementConfig.from_dict({"sweep": config.sweep.to_dict(), "colour": 1})
    with pytest.raises(MeasurementConfigError, match="kind"):
        MeasurementConfig.from_dict({"sweep": {"kind": "list", "line_times_us": [1]}})
    with pytest.raises(MeasurementConfigError, match="sweep"):
        MeasurementConfig.from_dict({"name": "x"})
    with pytest.raises(MeasurementConfigError, match="desconocidas"):
        SaveOptions.from_dict({"raw": True, "jpeg": True})
    with pytest.raises(MeasurementConfigError):
        MeasurementConfig.from_dict([1, 2])  # type: ignore[arg-type]


# -- presets ------------------------------------------------------------------------


def test_preset_round_trip(tmp_path: Path) -> None:
    """save_preset, list_presets and load_preset by name and by path."""
    config = sds_config()
    path = save_preset(config, "barrido-espejo", directory=tmp_path)
    assert path == tmp_path / "barrido-espejo.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == "hfoct.acquisition.preset"
    assert data["format_version"] == 1
    assert "saved_at" in data
    assert list_presets(tmp_path) == ["barrido-espejo"]
    assert load_preset("barrido-espejo", directory=tmp_path) == config
    assert load_preset(path) == config
    assert list_presets(tmp_path / "no-existe") == []


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("{not json", "JSON"),
        ('{"format": "otro", "format_version": 1, "config": {}}', "No es un preset"),
        (
            '{"format": "hfoct.acquisition.preset", "format_version": 2, "config": {}}',
            "Versión",
        ),
        (
            '{"format": "hfoct.acquisition.preset", "format_version": 1, '
            '"config": {}, "extra": 1}',
            "desconocidas",
        ),
        (
            '{"format": "hfoct.acquisition.preset", "format_version": 1, '
            '"config": {"sweep": {"kind": "explicit", "line_times_us": []}}}',
            "inválida",
        ),
    ],
)
def test_invalid_preset(tmp_path: Path, content: str, match: str) -> None:
    """An invalid preset raises PresetError and loads nothing."""
    path = tmp_path / "malo.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(PresetError, match=match):
        load_preset(path)


def test_missing_preset(tmp_path: Path) -> None:
    """A missing file is a PresetError."""
    with pytest.raises(PresetError):
        load_preset("nada", directory=tmp_path)


@pytest.mark.parametrize("name", ["barrido-espejo", "barrido-rapido"])
def test_example_presets_load(name: str) -> None:
    """The presets shipped with scripts/measure.py are valid."""
    config = load_preset(name, directory=SCRIPTS_PRESETS)
    wavelength = np.polynomial.polynomial.polyval(
        np.arange(2048, dtype=np.float64), default_calibration().coefficients_nm
    )
    context = PlanContext(processor=Processor(wavelength, ProcessingConfig()))
    assert plan_measurement(config, context).ok


def test_preferences_round_trip() -> None:
    """AcquisitionPreferences survive JSON; invalid sections are rejected."""
    preferences = AcquisitionPreferences(
        data_root="D:/datos",
        operator="Ana",
        last_config=sds_config(),
        cost=CostModel(apply_s=0.05),
    )
    data = json.loads(json.dumps(preferences.to_dict()))
    loaded = AcquisitionPreferences.from_dict(data)
    assert loaded.to_dict() == preferences.to_dict()
    assert AcquisitionPreferences.from_dict({}).last_config is None
    with pytest.raises(ValueError, match="desconocidas"):
        AcquisitionPreferences.from_dict({"colour": 1})
    with pytest.raises(ValueError, match="inválida"):
        AcquisitionPreferences.from_dict({"last_config": {"name": "x"}})

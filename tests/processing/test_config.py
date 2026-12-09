"""Tests of ProcessingConfig and ResolvedConfig: C1–C8, W1–W2, serialization."""

import json
import math

import numpy as np
import pytest

from hfoct.processing import (
    MAX_LENGTH_OPD,
    ProcessingConfig,
    ProcessingConfigError,
    SpectralAxis,
)


@pytest.fixture(scope="module")
def axis(wavelength_nm: np.ndarray) -> SpectralAxis:
    """Axis of the current calibration."""
    return SpectralAxis.from_wavelength(wavelength_nm)


# Defaults and resolution ----------------------------------------------------


def test_defaults_resolve_to_the_full_band(axis: SpectralAxis) -> None:
    """The defaults give the band of the SDS: 20.1 µm to 6.81 mm, 2048 bins."""
    resolved = ProcessingConfig().resolve(axis)
    assert resolved.axial_resolution_nm == pytest.approx(axis.detector_resolution_nm)
    assert resolved.dc_floor_nm == pytest.approx(2 * axis.detector_resolution_nm)
    assert resolved.min_opd_nm == pytest.approx(20_094, abs=1)
    assert resolved.max_opd_nm == axis.max_opd_limit_nm
    assert resolved.length_opd == 2048
    assert resolved.opd_step_nm == pytest.approx(3317, abs=1)
    assert resolved.warnings == ()
    assert resolved.max_opd_limit_nm == axis.max_opd_limit_nm
    assert resolved.max_depth_nm == axis.max_depth_nm
    assert resolved.natural_bin_nm == axis.natural_bin_nm


def test_opd_axis(axis: SpectralAxis) -> None:
    """opd_nm equals linspace(min, max, length, endpoint=False) and is read-only."""
    resolved = ProcessingConfig(
        min_opd_nm=1e6, max_opd_nm=2e6, length_opd=1000
    ).resolve(axis)
    expected = np.linspace(1e6, 2e6, 1000, endpoint=False)
    np.testing.assert_allclose(resolved.opd_nm, expected, rtol=1e-12)
    assert resolved.opd_step_nm == pytest.approx(1000.0)
    with pytest.raises(ValueError, match="read-only"):
        resolved.opd_nm[0] = 0.0


def test_gaussian_source_resolution(axis: SpectralAxis) -> None:
    """A4: Gaussian FWHM, limited by the detector for wide sources."""
    # (4·ln2/π)·λ0²/Δλ with λ0 = 834.0 nm and Δλ = 50 nm: 12.28 µm.
    resolved = ProcessingConfig(source_fwhm_nm=50.0).resolve(axis)
    expected = 4 * math.log(2) / math.pi * axis.center_wavelength_nm**2 / 50.0
    assert resolved.axial_resolution_nm == pytest.approx(expected)
    assert resolved.axial_resolution_nm == pytest.approx(12_277, abs=1)
    # A source wider than the detector is limited by the detector.
    wide = ProcessingConfig(source_fwhm_nm=500.0).resolve(axis)
    assert wide.axial_resolution_nm == axis.detector_resolution_nm


def test_dc_rejection_factor_moves_the_floor(axis: SpectralAxis) -> None:
    """A zero factor puts the band at OPD 0 without W2."""
    resolved = ProcessingConfig(dc_rejection_factor=0.0).resolve(axis)
    assert resolved.min_opd_nm == 0.0
    assert resolved.warnings == ()


def test_numbers_are_normalized() -> None:
    """Numbers are stored as float and int, so configs compare by value."""
    config = ProcessingConfig(
        min_opd_nm=1, max_opd_nm=np.float32(2e6), length_opd=np.int64(10)
    )
    assert isinstance(config.min_opd_nm, float)
    assert isinstance(config.max_opd_nm, float)
    assert type(config.length_opd) is int
    assert config == ProcessingConfig(min_opd_nm=1.0, max_opd_nm=2e6, length_opd=10)


# with_opd_step ----------------------------------------------------------------


def test_with_opd_step_exact() -> None:
    """An exact quotient is not rounded up by floating error."""
    config = ProcessingConfig.with_opd_step(100.0, 1.2e6, 3.0e6)
    assert config.length_opd == 18_000


def test_with_opd_step_rounds_up() -> None:
    """length_opd is rounded up, so the real step is at most the requested one."""
    config = ProcessingConfig.with_opd_step(
        300.0, 0.0, 1000.0, background_mode="frame_mean"
    )
    assert config.length_opd == 4  # step 250 ≤ 300
    assert config.background_mode == "frame_mean"


@pytest.mark.parametrize(
    ("args", "field"),
    [
        ((0.0, 0.0, 1e6), "length_opd"),
        ((-1.0, 0.0, 1e6), "length_opd"),
        ((math.nan, 0.0, 1e6), "length_opd"),
        ((10.0, None, 1e6), "min_opd_nm"),
        ((10.0, 0.0, None), "max_opd_nm"),
        ((1.0, 0.0, 1e6), "length_opd"),  # 10⁶ bins > MAX_LENGTH_OPD
        ((1e6, 0.0, 1e6), "length_opd"),  # 1 bin
        ((10.0, 2e6, 1e6), "max_opd_nm"),
    ],
)
def test_with_opd_step_errors(args: tuple, field: str) -> None:
    """with_opd_step reports the field of each invalid input."""
    with pytest.raises(ProcessingConfigError) as info:
        ProcessingConfig.with_opd_step(*args)
    assert info.value.field == field


def test_with_opd_step_rejects_length() -> None:
    """length_opd cannot be passed to with_opd_step."""
    with pytest.raises(ProcessingConfigError):
        ProcessingConfig.with_opd_step(10.0, 0.0, 1e6, length_opd=5)


# C1–C4, C8 in the constructor -----------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"min_opd_nm": -1.0}, "min_opd_nm"),  # C1
        ({"min_opd_nm": math.nan}, "min_opd_nm"),
        ({"min_opd_nm": math.inf}, "min_opd_nm"),
        ({"min_opd_nm": "1"}, "min_opd_nm"),
        ({"max_opd_nm": 0.0}, "max_opd_nm"),  # C2
        ({"max_opd_nm": -5.0}, "max_opd_nm"),
        ({"max_opd_nm": math.inf}, "max_opd_nm"),
        ({"min_opd_nm": 2e6, "max_opd_nm": 2e6}, "max_opd_nm"),
        ({"min_opd_nm": 3e6, "max_opd_nm": 2e6}, "max_opd_nm"),
        ({"length_opd": 1}, "length_opd"),  # C3
        ({"length_opd": MAX_LENGTH_OPD + 1}, "length_opd"),
        ({"length_opd": 2048.0}, "length_opd"),
        ({"length_opd": True}, "length_opd"),
        ({"dc_rejection_factor": -0.1}, "dc_rejection_factor"),  # C4
        ({"dc_rejection_factor": math.nan}, "dc_rejection_factor"),
        ({"dc_rejection_factor": None}, "dc_rejection_factor"),
        ({"source_fwhm_nm": 0.0}, "source_fwhm_nm"),
        ({"source_fwhm_nm": -3.0}, "source_fwhm_nm"),
        ({"source_fwhm_nm": math.inf}, "source_fwhm_nm"),
        ({"background_mode": "mean"}, "background_mode"),  # C8
        ({"background_mode": None}, "background_mode"),
    ],
)
def test_constructor_errors(kwargs: dict, field: str) -> None:
    """C1–C4 and C8 raise ProcessingConfigError with the field."""
    with pytest.raises(ProcessingConfigError) as info:
        ProcessingConfig(**kwargs)
    assert info.value.field == field
    assert str(info.value)


def test_limits_are_accepted() -> None:
    """The limits of each range are valid."""
    ProcessingConfig(length_opd=2)
    ProcessingConfig(length_opd=MAX_LENGTH_OPD)
    ProcessingConfig(min_opd_nm=0.0, dc_rejection_factor=0.0)
    for mode in ("none", "reference", "frame_mean"):
        ProcessingConfig(background_mode=mode)


# C5, C6 and W1, W2 in resolve() ---------------------------------------------


def test_c5_max_above_the_aliasing_limit(axis: SpectralAxis) -> None:
    """C5: max_opd above the aliasing limit fails in resolve()."""
    with pytest.raises(ProcessingConfigError, match="6.81 mm") as info:
        ProcessingConfig(max_opd_nm=axis.max_opd_limit_nm * 1.001).resolve(axis)
    assert info.value.field == "max_opd_nm"
    ProcessingConfig(max_opd_nm=axis.max_opd_limit_nm).resolve(axis)


def test_c6_band_narrower_than_the_resolution(axis: SpectralAxis) -> None:
    """C6: a band narrower than the resolution fails in resolve()."""
    with pytest.raises(ProcessingConfigError) as info:
        ProcessingConfig(min_opd_nm=1e6, max_opd_nm=1e6 + 9_000).resolve(axis)
    assert info.value.field == "min_opd_nm"
    ProcessingConfig(min_opd_nm=1e6, max_opd_nm=1e6 + 10_100).resolve(axis)


def test_c6_includes_min_above_the_automatic_max(axis: SpectralAxis) -> None:
    """C6 covers min ≥ the automatic max."""
    with pytest.raises(ProcessingConfigError) as info:
        ProcessingConfig(min_opd_nm=7e6).resolve(axis)
    assert info.value.field == "min_opd_nm"


def test_c6_with_automatic_min(axis: SpectralAxis) -> None:
    """C6 covers an explicit max below the automatic min."""
    # The DC floor (20.1 µm) is above max_opd_nm.
    with pytest.raises(ProcessingConfigError) as info:
        ProcessingConfig(max_opd_nm=25_000).resolve(axis)
    assert info.value.field == "min_opd_nm"


def test_w1_step_coarser_than_half_the_resolution(axis: SpectralAxis) -> None:
    """W1: step > resolution/2 warns."""
    resolved = ProcessingConfig(length_opd=512).resolve(axis)
    assert len(resolved.warnings) == 1
    assert "entre bins" in resolved.warnings[0]


def test_w2_min_below_the_dc_floor(axis: SpectralAxis) -> None:
    """W2: min_opd below the DC floor warns."""
    resolved = ProcessingConfig(min_opd_nm=5_000.0).resolve(axis)
    assert len(resolved.warnings) == 1
    assert "lóbulo de DC" in resolved.warnings[0]


def test_both_warnings(axis: SpectralAxis) -> None:
    """W1 and W2 can appear together."""
    resolved = ProcessingConfig(min_opd_nm=0.0, length_opd=100).resolve(axis)
    assert len(resolved.warnings) == 2


# Serialization (C7) ---------------------------------------------------------


@pytest.mark.parametrize(
    "config",
    [
        ProcessingConfig(),
        ProcessingConfig(
            min_opd_nm=1.2e6,
            max_opd_nm=3e6,
            length_opd=18_000,
            dc_rejection_factor=1.5,
            source_fwhm_nm=67.0,
            background_mode="reference",
        ),
    ],
)
def test_config_round_trip_through_json(config: ProcessingConfig) -> None:
    """to_dict/from_dict survive JSON with the field names as keys."""
    data = json.loads(json.dumps(config.to_dict()))
    assert set(data) == {
        "min_opd_nm",
        "max_opd_nm",
        "length_opd",
        "dc_rejection_factor",
        "source_fwhm_nm",
        "background_mode",
    }
    assert ProcessingConfig.from_dict(data) == config


def test_from_dict_missing_keys_take_defaults() -> None:
    """Missing keys take their defaults."""
    assert ProcessingConfig.from_dict({"length_opd": 4096}) == ProcessingConfig(
        length_opd=4096
    )


@pytest.mark.parametrize(
    "data",
    [
        {"unknown": 1},
        {"length_opd": 2048, "axial_resolution": 10.0},
        {"length_opd": "2048"},
        {"min_opd_nm": [1.0]},
        {"background_mode": 3},
        {"dc_rejection_factor": "2"},
        {1: 2},
    ],
)
def test_c7_from_dict_errors(data: dict) -> None:
    """C7: unknown keys and invalid types raise."""
    with pytest.raises(ProcessingConfigError):
        ProcessingConfig.from_dict(data)


def test_c7_from_dict_not_a_mapping() -> None:
    """C7: a non-mapping raises."""
    with pytest.raises(ProcessingConfigError):
        ProcessingConfig.from_dict([("length_opd", 4)])  # type: ignore[arg-type]


def test_resolved_to_dict(axis: SpectralAxis) -> None:
    """ResolvedConfig.to_dict has the scalars and config, without opd_nm."""
    config = ProcessingConfig(min_opd_nm=0.0, length_opd=100)
    resolved = config.resolve(axis)
    data = json.loads(json.dumps(resolved.to_dict()))
    assert "opd_nm" not in data
    assert ProcessingConfig.from_dict(data["config"]) == config
    assert data["length_opd"] == 100
    assert data["opd_step_nm"] == pytest.approx(resolved.opd_step_nm)
    assert data["axial_resolution_nm"] == pytest.approx(resolved.axial_resolution_nm)
    assert len(data["warnings"]) == 2
    rebuilt = data["min_opd_nm"] + data["opd_step_nm"] * np.arange(data["length_opd"])
    np.testing.assert_allclose(rebuilt, resolved.opd_nm)

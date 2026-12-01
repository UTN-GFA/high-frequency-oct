"""Tests of SensorSettings: ranges, the int/ltm rule, bit depth and derivatives."""

import dataclasses

import pytest

from hfoct.spectrometer import DEFAULT_SETTINGS, InvalidSettingsError, SensorSettings
from hfoct.spectrometer.settings import (
    GAIN_RANGE,
    INTEGRATION_TIME_RANGE_US,
    LINE_TIME_RANGE_US,
    MAX_LINE_RATE_HZ,
    MIN_DEAD_TIME_US,
    OFFSET_RANGE,
)

VALID = {"gain": 187, "offset": 255, "integration_time_us": 90, "line_time_us": 100}


def make(**changes: object) -> SensorSettings:
    """Build settings from VALID with some fields replaced."""
    return SensorSettings(**{**VALID, **changes})


def test_constants_match_the_sds() -> None:
    """The limits are the ones documented, with ltm starting at 25 µs."""
    assert GAIN_RANGE == (0, 255)
    assert OFFSET_RANGE == (0, 255)
    assert INTEGRATION_TIME_RANGE_US == (1, 32_767)
    assert LINE_TIME_RANGE_US == (25, 65_535)
    assert MIN_DEAD_TIME_US == 2
    assert MAX_LINE_RATE_HZ == 40_000


def test_default_settings_follow_manual_example() -> None:
    """DEFAULT_SETTINGS is the §1.4 example sequence."""
    assert DEFAULT_SETTINGS == SensorSettings(187, 255, 90, 100)


@pytest.mark.parametrize(
    ("field", "value_range"),
    [
        ("gain", GAIN_RANGE),
        ("offset", OFFSET_RANGE),
        ("line_time_us", LINE_TIME_RANGE_US),
    ],
)
def test_range_edges_accepted_and_rejected(
    field: str, value_range: tuple[int, int]
) -> None:
    """Both edges are valid; one step outside is not."""
    low, high = value_range
    # Keep int <= ltm - 2 satisfied when sweeping ltm.
    extra = {"integration_time_us": 1} if field == "line_time_us" else {}
    for value in (low, high):
        assert getattr(make(**{field: value}, **extra), field) == value
    for value in (low - 1, high + 1):
        with pytest.raises(InvalidSettingsError) as info:
            make(**{field: value}, **extra)
        assert len(info.value.violations) == 1
        assert field in info.value.violations[0]


def test_integration_time_range() -> None:
    """Integration time spans 1 to 32 767 µs."""
    low, high = INTEGRATION_TIME_RANGE_US
    assert make(integration_time_us=low).integration_time_us == low
    assert make(
        integration_time_us=high, line_time_us=high + MIN_DEAD_TIME_US
    ).integration_time_us == high
    with pytest.raises(InvalidSettingsError):
        make(integration_time_us=low - 1)
    with pytest.raises(InvalidSettingsError):
        make(integration_time_us=high + 1, line_time_us=LINE_TIME_RANGE_US[1])


def test_integration_must_be_two_us_below_line_time() -> None:
    """The rule int <= ltm - 2 holds at the edge and fails one µs above."""
    assert make(integration_time_us=98, line_time_us=100).integration_time_us == 98
    with pytest.raises(InvalidSettingsError) as info:
        make(integration_time_us=99, line_time_us=100)
    assert len(info.value.violations) == 1
    assert "integration_time_us" in info.value.violations[0]


def test_invalid_values_are_not_clipped() -> None:
    """Nothing is corrected silently: the error carries the requested values."""
    with pytest.raises(InvalidSettingsError) as info:
        make(line_time_us=22, integration_time_us=10)
    assert "22" in info.value.violations[0]


def test_all_violations_reported_together() -> None:
    """Every rule that fails is listed, in Spanish, in one exception."""
    with pytest.raises(InvalidSettingsError) as info:
        SensorSettings(gain=-1, offset=256, integration_time_us=0, line_time_us=10)
    violations = info.value.violations
    assert isinstance(violations, tuple)
    assert len(violations) == 4
    assert all("debe" in text for text in violations)
    assert str(info.value).startswith("Parámetros inválidos")


def test_range_and_dead_time_violations_together() -> None:
    """A range violation does not hide the int/ltm rule."""
    with pytest.raises(InvalidSettingsError) as info:
        SensorSettings(gain=300, offset=0, integration_time_us=24, line_time_us=25)
    assert len(info.value.violations) == 2


@pytest.mark.parametrize("value", [1.5, 100.0, "100", True, None])
def test_non_integer_values_rejected(value: object) -> None:
    """All four fields must be int; floats, strings and bools are rejected."""
    with pytest.raises(InvalidSettingsError) as info:
        make(gain=value)
    assert "entero" in info.value.violations[0]


def test_invalid_settings_error_is_a_value_error() -> None:
    """InvalidSettingsError derives from ValueError, as the SDS states."""
    with pytest.raises(ValueError, match="gain"):
        make(gain=-1)


def test_settings_are_immutable_and_compare_by_value() -> None:
    """Frozen dataclass, equal and hashable by value."""
    settings = make()
    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.gain = 1  # type: ignore[misc]
    assert settings == make()
    assert hash(settings) == hash(make())


@pytest.mark.parametrize(
    ("line_time_us", "bit_depth"),
    [
        (65_535, 12),
        (100, 12),
        (84, 12),
        (83, 11),
        (42, 11),
        (41, 10),
        (25, 10),
    ],
)
def test_bit_depth_table(line_time_us: int, bit_depth: int) -> None:
    """A2: 12 bit at >= 84 µs, 11 bit from 42 to 83 µs, 10 bit from 25 to 41."""
    settings = make(line_time_us=line_time_us, integration_time_us=1)
    assert settings.bit_depth == bit_depth


def test_line_rate() -> None:
    """line_rate_hz is 1e6 / ltm."""
    assert make(line_time_us=100).line_rate_hz == pytest.approx(10_000)
    assert make(line_time_us=25, integration_time_us=1).line_rate_hz == 40_000


def test_block_period() -> None:
    """block_period_s is L · ltm · 1e-6."""
    assert make(line_time_us=100).block_period_s(100) == pytest.approx(0.01)
    with pytest.raises(ValueError, match="lines_per_frame"):
        make().block_period_s(0)


@pytest.mark.parametrize(
    ("n_lines", "blocks"), [(0, 0), (1, 1), (100, 1), (101, 2), (1000, 10)]
)
def test_read_duration_rounds_up_to_whole_blocks(n_lines: int, blocks: int) -> None:
    """read_duration_s is ceil(n / L) · L · ltm · 1e-6."""
    settings = make(line_time_us=100)
    assert settings.read_duration_s(n_lines, 100) == pytest.approx(blocks * 0.01)


def test_read_duration_rejects_negative_lines() -> None:
    """A negative line count is an error, not zero."""
    with pytest.raises(ValueError, match="n_lines"):
        make().read_duration_s(-1, 100)

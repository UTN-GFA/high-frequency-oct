"""Tests of AppPreferences JSON persistence and fault tolerance (without Qt)."""

import logging
from pathlib import Path

import pytest

from hfoct.acquisition import (
    AcquisitionPreferences,
    ExplicitLineTimes,
    MeasurementConfig,
)
from hfoct.app import (
    FORMAT_VERSION,
    AppPreferences,
    load_preferences,
    save_preferences,
)
from hfoct.live_view import LiveViewConfig
from hfoct.processing import ProcessingConfig
from hfoct.spectrometer import SensorSettings, SpectrometerPreferences


def test_round_trip_all_sections(tmp_path: Path) -> None:
    """All four sections survive JSON serialization atomically."""
    prefs = AppPreferences(
        spectrometer=SpectrometerPreferences(
            camera_id="img0",
            settings=SensorSettings(120, 200, 80, 150),
            calibration_path="cal.json",
        ),
        processing=ProcessingConfig(
            min_opd_nm=200_000.0,
            max_opd_nm=400_000.0,
            length_opd=1024,
            background_mode="frame_mean",
        ),
        live_view=LiveViewConfig(refresh_rate_hz=15.0, antialias=True),
        acquisition=AcquisitionPreferences(
            data_root=str(tmp_path / "datos"),
            operator="Ana",
            last_config=MeasurementConfig(sweep=ExplicitLineTimes((100.0, 200.0))),
        ),
    )
    target = tmp_path / "sub" / "preferences.json"
    saved = save_preferences(prefs, target)
    assert saved == target
    assert target.is_file()
    assert not target.with_name("preferences.json.tmp").exists()

    loaded, warnings = load_preferences(target)
    assert warnings == ()
    assert loaded.to_dict() == prefs.to_dict()


def test_missing_file_returns_defaults_without_warnings(tmp_path: Path) -> None:
    """A nonexistent preferences file returns defaults silently."""
    loaded, warnings = load_preferences(tmp_path / "missing.json")
    assert warnings == ()
    assert loaded.to_dict() == AppPreferences().to_dict()


def test_malformed_json_and_bad_root_or_version(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Corrupt JSON, non-dict root or wrong version fall back to defaults."""
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        loaded, warnings = load_preferences(bad_json)
    assert warnings
    assert loaded.to_dict() == AppPreferences().to_dict()

    prefs, warnings_list = AppPreferences.from_dict([1, 2, 3])
    assert warnings_list
    assert prefs.to_dict() == AppPreferences().to_dict()

    prefs_v, warnings_v = AppPreferences.from_dict({"format_version": 99})
    assert warnings_v
    assert prefs_v.to_dict() == AppPreferences().to_dict()

    prefs_b, warnings_b = AppPreferences.from_dict({"format_version": True})
    assert warnings_b
    assert prefs_b.to_dict() == AppPreferences().to_dict()


@pytest.mark.parametrize(
    ("bad_section", "bad_value"),
    [
        ("spectrometer", {"settings": {"gain": 999}}),
        ("processing", {"length_opd": -5}),
        ("live_view", {"refresh_rate_hz": 999.0}),
        ("acquisition", {"unknown_key": 1}),
    ],
)
def test_corrupt_section_preserves_other_sections(
    bad_section: str, bad_value: object
) -> None:
    """An invalid section is discarded while valid sibling sections remain."""
    valid = AppPreferences(
        spectrometer=SpectrometerPreferences(camera_id="img0"),
        processing=ProcessingConfig(length_opd=1024),
        live_view=LiveViewConfig(refresh_rate_hz=15.0),
        acquisition=AcquisitionPreferences(operator="Ana"),
    )
    payload = valid.to_dict()
    payload["format_version"] = FORMAT_VERSION
    payload[bad_section] = bad_value

    loaded, warnings = AppPreferences.from_dict(payload)
    assert len(warnings) == 1
    assert bad_section in warnings[0]

    defaults = AppPreferences()
    if bad_section != "spectrometer":
        assert loaded.spectrometer == valid.spectrometer
    else:
        assert loaded.spectrometer == defaults.spectrometer
    if bad_section != "processing":
        assert loaded.processing == valid.processing
    else:
        assert loaded.processing == defaults.processing
    if bad_section != "live_view":
        assert loaded.live_view == valid.live_view
    else:
        assert loaded.live_view == defaults.live_view
    if bad_section != "acquisition":
        assert loaded.acquisition.to_dict() == valid.acquisition.to_dict()
    else:
        assert loaded.acquisition.to_dict() == defaults.acquisition.to_dict()

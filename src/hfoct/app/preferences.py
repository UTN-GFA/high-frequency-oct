"""Application preferences in JSON, combining the four modules (Model, without Qt)."""

import json
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hfoct.acquisition import AcquisitionPreferences, MeasurementConfigError
from hfoct.live_view import LiveViewConfig, LiveViewConfigError
from hfoct.processing import ProcessingConfig, ProcessingConfigError
from hfoct.spectrometer import InvalidSettingsError, SpectrometerPreferences

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
"""JSON schema version written by :meth:`AppPreferences.to_dict`."""
PREFERENCES_FILE_NAME = "preferences.json"
APP_DIR_NAME = "hfoct"


def default_config_dir() -> Path:
    """Return the per-user configuration directory without importing Qt.

    On Windows this is ``%LOCALAPPDATA%/hfoct``; elsewhere it follows
    ``$XDG_CONFIG_HOME/hfoct`` (``~/.config/hfoct`` by default).

    Returns:
        Directory path (not created here).

    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        root = Path(base) if base else Path.home() / ".config"
    return root / APP_DIR_NAME


def default_preferences_path() -> Path:
    """Return the default path of ``preferences.json``.

    Returns:
        ``default_config_dir() / "preferences.json"``.

    """
    return default_config_dir() / PREFERENCES_FILE_NAME


@dataclass(frozen=True)
class AppPreferences:
    """Combined preferences of the four modules.

    Attributes:
        spectrometer: Last camera, sensor settings and calibration path.
        processing: Analysis band, length, DC rejection and background mode.
        live_view: Refresh rate, plot layout, antialiasing and capture blocks.
        acquisition: Data folder, operator, last config and cost model.

    """

    spectrometer: SpectrometerPreferences = field(
        default_factory=SpectrometerPreferences
    )
    processing: ProcessingConfig = field(default_factory=ProcessingConfig)
    live_view: LiveViewConfig = field(default_factory=LiveViewConfig)
    acquisition: AcquisitionPreferences = field(default_factory=AcquisitionPreferences)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary with ``format_version``.

        Returns:
            Dictionary accepted by :meth:`from_dict`.

        """
        return {
            "format_version": FORMAT_VERSION,
            "spectrometer": self.spectrometer.to_dict(),
            "processing": self.processing.to_dict(),
            "live_view": self.live_view.to_dict(),
            "acquisition": self.acquisition.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: object) -> tuple["AppPreferences", tuple[str, ...]]:
        """Parse preferences, discarding any invalid section with a warning.

        Args:
            data: Decoded JSON object.

        Returns:
            ``(preferences, warnings)``; any warning is in Spanish.

        """
        defaults = cls()
        if not isinstance(data, dict):
            msg = f"Las preferencias deben ser un objeto JSON (se recibió {data!r})"
            return defaults, (msg,)

        version = data.get("format_version")
        if version is not None and (
            isinstance(version, bool) or version != FORMAT_VERSION
        ):
            msg = (
                f"Versión de preferencias no soportada ({version!r}); "
                "se usan los valores por defecto"
            )
            return defaults, (msg,)

        warnings: list[str] = []
        spectrometer = _parse_section(
            data,
            "spectrometer",
            SpectrometerPreferences.from_dict,
            defaults.spectrometer,
            (InvalidSettingsError, ValueError, TypeError),
            warnings,
        )
        processing = _parse_section(
            data,
            "processing",
            ProcessingConfig.from_dict,
            defaults.processing,
            (ProcessingConfigError, ValueError, TypeError),
            warnings,
        )
        live_view = _parse_section(
            data,
            "live_view",
            LiveViewConfig.from_dict,
            defaults.live_view,
            (LiveViewConfigError, ValueError, TypeError),
            warnings,
        )
        acquisition = _parse_section(
            data,
            "acquisition",
            AcquisitionPreferences.from_dict,
            defaults.acquisition,
            (MeasurementConfigError, ValueError, TypeError),
            warnings,
        )
        return (
            cls(
                spectrometer=spectrometer,
                processing=processing,
                live_view=live_view,
                acquisition=acquisition,
            ),
            tuple(warnings),
        )


def _parse_section[T](  # noqa: PLR0913
    data: dict[str, Any],
    key: str,
    loader: Callable[[Any], T],
    default: T,
    errors: tuple[type[Exception], ...],
    warnings: list[str],
) -> T:
    raw = data.get(key)
    if raw is None:
        return default
    try:
        return loader(raw)
    except errors as error:
        warnings.append(f"Se descartó la sección de preferencias {key!r}: {error}")
        return default


def load_preferences(
    path: Path | None = None,
) -> tuple[AppPreferences, tuple[str, ...]]:
    """Read preferences from JSON; never raises on missing or invalid files.

    Args:
        path: File to read; ``None`` uses :func:`default_preferences_path`.

    Returns:
        ``(preferences, warnings)``. Missing files return defaults with no
        warnings; invalid files or sections are logged and reported in
        ``warnings``.

    """
    target = default_preferences_path() if path is None else Path(path)
    if not target.exists():
        return AppPreferences(), ()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        msg = f"No se pudieron leer las preferencias en {target}: {error}"
        logger.warning("%s", msg)
        return AppPreferences(), (msg,)
    prefs, warnings = AppPreferences.from_dict(data)
    for warning in warnings:
        logger.warning("%s", warning)
    return prefs, warnings


def save_preferences(preferences: AppPreferences, path: Path | None = None) -> Path:
    """Write preferences atomically as formatted UTF-8 JSON.

    Args:
        preferences: Preferences to persist.
        path: Destination file; ``None`` uses :func:`default_preferences_path`.

    Returns:
        Path of the written file.

    """
    target = default_preferences_path() if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp")
    payload = json.dumps(preferences.to_dict(), indent=2, ensure_ascii=False)
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(target)
    return target

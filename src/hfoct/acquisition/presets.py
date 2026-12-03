"""Measurement presets: a ``MeasurementConfig`` in a JSON file.

Format::

    {"format": "hfoct.acquisition.preset", "format_version": 1,
     "saved_at": "2026-11-26T15:30:12-03:00", "config": {...}}

A preset does not include ``ProcessingConfig``: the measurement uses the one
of the session, which is saved in each manifest. The application keeps them in
``<AppConfigLocation>/presets/acquisition/<name>.json``.
"""

import json
import os
from datetime import datetime
from pathlib import Path

from hfoct.acquisition.config import MeasurementConfig
from hfoct.acquisition.errors import MeasurementConfigError, PresetError

PRESET_FORMAT = "hfoct.acquisition.preset"
PRESET_FORMAT_VERSION = 1
PRESET_SUFFIX = ".json"
_PRESET_KEYS = {"format", "format_version", "saved_at", "config"}


def preset_path(name_or_path: str | Path, directory: str | Path | None = None) -> Path:
    """Resolve a preset name or path.

    Args:
        name_or_path: A path, or a bare name such as ``"barrido-espejo"``.
        directory: Folder of the presets, used for bare names.

    Returns:
        The path, with ``.json`` added if it had no suffix.

    """
    path = Path(name_or_path)
    if path.suffix != PRESET_SUFFIX:
        path = path.with_name(path.name + PRESET_SUFFIX)
    if directory is not None and not path.is_absolute() and path.parent == Path():
        path = Path(directory) / path
    return path


def preset_to_dict(config: MeasurementConfig) -> dict[str, object]:
    """Return the JSON document of a preset.

    Args:
        config: The configuration.

    Returns:
        The document, with the current time as ``saved_at``.

    """
    return {
        "format": PRESET_FORMAT,
        "format_version": PRESET_FORMAT_VERSION,
        "saved_at": datetime.now().astimezone().isoformat(),
        "config": config.to_dict(),
    }


def preset_from_dict(data: object) -> MeasurementConfig:
    """Build the configuration of a preset document.

    Args:
        data: The parsed JSON.

    Returns:
        The configuration.

    Raises:
        PresetError: If the document has unknown keys, another format or
            version, or an invalid configuration.

    """
    if not isinstance(data, dict):
        msg = "El preset debe ser un objeto JSON"
        raise PresetError(msg)
    unknown = sorted(set(data) - _PRESET_KEYS)
    if unknown:
        msg = f"El preset tiene claves desconocidas: {unknown}"
        raise PresetError(msg)
    if data.get("format") != PRESET_FORMAT:
        msg = f"No es un preset de medición (format = {data.get('format')!r})"
        raise PresetError(msg)
    if data.get("format_version") != PRESET_FORMAT_VERSION:
        msg = (
            f"Versión de preset {data.get('format_version')!r} no soportada "
            f"(se esperaba {PRESET_FORMAT_VERSION})"
        )
        raise PresetError(msg)
    if "config" not in data:
        msg = "El preset no tiene «config»"
        raise PresetError(msg)
    try:
        return MeasurementConfig.from_dict(data["config"])
    except MeasurementConfigError as error:
        msg = f"Configuración inválida en el preset: {error}"
        raise PresetError(msg) from error


def load_preset(
    name_or_path: str | Path, *, directory: str | Path | None = None
) -> MeasurementConfig:
    """Load a preset.

    Args:
        name_or_path: A path, or a bare name resolved in ``directory``.
        directory: Folder of the presets.

    Returns:
        The configuration.

    Raises:
        PresetError: If the file is missing, is not JSON, or is not a valid
            preset of this version. Nothing is loaded.

    """
    path = preset_path(name_or_path, directory)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        msg = f"No se pudo leer el preset {path}: {error}"
        raise PresetError(msg) from error
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        msg = f"El preset {path.name} no es JSON válido: {error}"
        raise PresetError(msg) from error
    return preset_from_dict(data)


def save_preset(
    config: MeasurementConfig,
    name_or_path: str | Path,
    *,
    directory: str | Path | None = None,
) -> Path:
    """Save a preset atomically (``.tmp`` and rename), overwriting it.

    Args:
        config: The configuration.
        name_or_path: A path, or a bare name resolved in ``directory``.
        directory: Folder of the presets; created if missing.

    Returns:
        The path written.

    Raises:
        PresetError: If the file cannot be written.

    """
    path = preset_path(name_or_path, directory)
    text = json.dumps(preset_to_dict(config), ensure_ascii=False, indent=1)
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)  # noqa: PTH105 (atomic replacement)
    except OSError as error:
        msg = f"No se pudo guardar el preset {path}: {error}"
        raise PresetError(msg) from error
    return path


def list_presets(directory: str | Path) -> list[str]:
    """List the presets of a folder.

    Args:
        directory: Folder of the presets.

    Returns:
        Names without ``.json``, sorted; empty if the folder does not exist.

    """
    folder = Path(directory)
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob(f"*{PRESET_SUFFIX}") if p.is_file())

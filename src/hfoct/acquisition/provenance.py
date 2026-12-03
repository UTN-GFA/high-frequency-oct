"""Provenance saved with each measurement: software versions, git and device."""

import importlib.metadata
import logging
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

from hfoct.spectrometer import SpectrometerInfo

logger = logging.getLogger(__name__)

PACKAGE_NAME = "high-frequency-oct"
GIT_TIMEOUT_S = 5.0
_DISTRIBUTIONS = {
    "numpy": "numpy",
    "scipy": "scipy",
    "h5py": "h5py",
    "pylablib": "pylablib-lightweight",
}


def _version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def _git(*args: str) -> str | None:
    package_dir = Path(__file__).resolve().parent
    try:
        result = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=package_dir,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout


def git_state() -> tuple[str | None, bool | None]:
    """Return the commit of the package checkout and whether it has changes.

    Returns:
        ``(commit, dirty)``; ``(None, None)`` without git or outside a
        repository, with a warning in the log.

    """
    commit = _git("rev-parse", "HEAD")
    if commit is None:
        logger.warning("No se pudo leer el commit de git: git_commit = null")
        return None, None
    status = _git("status", "--porcelain")
    return commit.strip(), bool(status.strip()) if status is not None else None


def software_info() -> dict[str, Any]:
    """Return the versions saved in ``measurement.json`` under ``software``.

    Returns:
        ``hfoct_version``, ``git_commit``, ``git_dirty``, the versions of
        Python, numpy, scipy, h5py and pylablib, and the operating system.

    """
    commit, dirty = git_state()
    info: dict[str, Any] = {
        "hfoct_version": _version(PACKAGE_NAME),
        "git_commit": commit,
        "git_dirty": dirty,
        "python": sys.version.split()[0],
    }
    for key, distribution in _DISTRIBUTIONS.items():
        info[key] = _version(distribution)
    info["os"] = platform.platform()
    return info


def spectrometer_info(info: SpectrometerInfo) -> dict[str, Any]:
    """Return the description of the device saved under ``spectrometer``.

    Args:
        info: The connected spectrometer.

    Returns:
        Identity, calibration and the wavelength axis as a list, in nm.

    """
    return {
        "camera_id": info.camera_id,
        "model": info.model,
        "n_pixels": info.n_pixels,
        "lines_per_frame": info.lines_per_frame,
        "bits_per_pixel": info.bits_per_pixel,
        "grabber_serial": info.grabber_serial,
        "calibration": list(info.calibration),
        "calibration_source": info.calibration_source,
        "calibration_date": info.calibration_date,
        "wavelength_nm": info.wavelength_nm.tolist(),
        "simulated": info.camera_id == "sim",
    }

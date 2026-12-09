"""Logging configuration: console plus a rotating file in the user data dir.

Every other module only calls ``logging.getLogger(__name__)``; the
application calls :func:`configure_logging` once at startup.
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_DIR_NAME = "hfoct"
LOG_FILE_NAME = "hfoct.log"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5
LOG_FORMAT = "%(asctime)s %(levelname)-8s %(threadName)s %(name)s: %(message)s"

# Marks the handlers installed here, so a second call replaces them instead of
# duplicating every record.
_HANDLER_TAG = "_hfoct_handler"


def default_log_dir() -> Path:
    """Return the per-user directory where the log file lives.

    On Windows this is ``%LOCALAPPDATA%/hfoct/logs``; elsewhere it follows
    ``$XDG_DATA_HOME`` (``~/.local/share`` by default).

    Returns:
        The directory path. It is not created here.

    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_DATA_HOME")
        root = Path(base) if base else Path.home() / ".local" / "share"
    return root / APP_DIR_NAME / "logs"


def tolerate_console_encoding() -> None:
    """Replace characters the console cannot encode instead of failing.

    A Windows console or redirected stream using a legacy code page (cp1252,
    cp850) cannot encode symbols such as "→" or "—". Setting
    ``errors="replace"`` avoids ``UnicodeEncodeError`` in ``StreamHandler``
    while preserving accents supported by the active code page.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def configure_logging(
    log_dir: Path | None = None, *, level: int = logging.INFO
) -> Path:
    """Send log records to the console and to a rotating file.

    Calling it again replaces the handlers installed by the previous call.

    Args:
        log_dir: Directory for the log file. ``None`` uses
            :func:`default_log_dir`; tests pass a temporary directory.
        level: Minimum level of the root logger.

    Returns:
        Path of the log file.

    """
    tolerate_console_encoding()
    directory = default_log_dir() if log_dir is None else Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True)
    log_file = directory / LOG_FILE_NAME

    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            root.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(LOG_FORMAT)
    console = logging.StreamHandler()
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    for handler in (console, file_handler):
        handler.setFormatter(formatter)
        setattr(handler, _HANDLER_TAG, True)
        root.addHandler(handler)
    root.setLevel(level)
    return log_file

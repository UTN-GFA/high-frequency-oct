"""Application: main window, module composition, preferences and logging.

Importing this package never loads PySide6 or pyqtgraph: :class:`MainWindow` is
imported lazily on first access (PEP 562).
"""

from typing import TYPE_CHECKING, Any

from hfoct.app.log_setup import (
    configure_logging,
    default_log_dir,
    tolerate_console_encoding,
)
from hfoct.app.preferences import (
    FORMAT_VERSION,
    PREFERENCES_FILE_NAME,
    AppPreferences,
    default_config_dir,
    default_preferences_path,
    load_preferences,
    save_preferences,
)

if TYPE_CHECKING:
    from hfoct.app.window import MainWindow


def __getattr__(name: str) -> Any:  # noqa: ANN401
    """Import ``MainWindow`` (Qt) on first access.

    Raises:
        AttributeError: If ``name`` is not part of the package.

    """
    if name != "MainWindow":
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)
    from hfoct.app.window import MainWindow  # noqa: PLC0415

    globals()[name] = MainWindow
    return MainWindow


__all__ = [
    "FORMAT_VERSION",
    "PREFERENCES_FILE_NAME",
    "AppPreferences",
    "MainWindow",
    "configure_logging",
    "default_config_dir",
    "default_log_dir",
    "default_preferences_path",
    "load_preferences",
    "save_preferences",
    "tolerate_console_encoding",
]

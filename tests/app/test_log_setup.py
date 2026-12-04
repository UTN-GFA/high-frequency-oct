"""Tests of the logging setup and of the application entry point."""

import io
import logging
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer

from hfoct.__main__ import main
from hfoct.app import MainWindow
from hfoct.app import window as window_module
from hfoct.app.log_setup import LOG_FILE_NAME, configure_logging, default_log_dir


@pytest.fixture(autouse=True)
def restore_root_logger() -> Iterator[None]:
    """Remove the handlers a test installs on the root logger."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.fixture
def user_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the per-user data directory to a temporary folder."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    return tmp_path


def test_writes_to_injected_directory(tmp_path: Path) -> None:
    """Records reach the rotating file in the given directory."""
    log_file = configure_logging(tmp_path / "logs")
    logging.getLogger("hfoct.test").warning("mensaje de prueba")
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert log_file == tmp_path / "logs" / LOG_FILE_NAME
    assert "mensaje de prueba" in log_file.read_text(encoding="utf-8")


def test_second_call_does_not_duplicate_handlers(tmp_path: Path) -> None:
    """Calling twice replaces the handlers instead of adding more."""
    configure_logging(tmp_path)
    count = len(logging.getLogger().handlers)
    configure_logging(tmp_path)
    assert len(logging.getLogger().handlers) == count


def test_default_dir_is_under_user_data(user_data: Path) -> None:
    """Without an explicit path the log goes to the user data directory."""
    assert default_log_dir() == user_data / "hfoct" / "logs"


def test_console_encoding_tolerates_cp1252(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Legacy cp1252 stderr keeps accents and replaces unencodable symbols."""
    buffer = io.BytesIO()
    wrapper = io.TextIOWrapper(buffer, encoding="cp1252")
    monkeypatch.setattr(sys, "stderr", wrapper)
    configure_logging(tmp_path / "logs")
    logging.getLogger("hfoct.test").info("Medición: 100 µs → 200 µs — ok")
    for handler in logging.getLogger().handlers:
        handler.flush()
    wrapper.flush()
    text = buffer.getvalue().decode("cp1252")
    assert "Medición: 100 µs" in text
    assert "?" in text


def test_main_with_sim_exits_cleanly(
    user_data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``hfoct --sim`` starts MainWindow offscreen, logs, closes and returns 0."""
    prefs_file = tmp_path / "config" / "preferences.json"
    monkeypatch.setattr(window_module, "qt_preferences_path", lambda: prefs_file)
    original_show = MainWindow.show

    def show_and_close(self: MainWindow) -> None:
        original_show(self)
        QTimer.singleShot(150, self.close)

    monkeypatch.setattr(MainWindow, "show", show_and_close)
    assert main(["--sim"]) == 0
    assert (user_data / "hfoct" / "logs" / LOG_FILE_NAME).exists()
    assert prefs_file.is_file()


def test_import_app_without_qt() -> None:
    """Importing hfoct.app and running ``--version`` leave PySide6 unloaded."""
    code = (
        "import sys, hfoct.app; "
        "assert 'PySide6' not in sys.modules, 'PySide6 importado'"
    )
    res = subprocess.run([sys.executable, "-c", code], check=False, timeout=60)
    assert res.returncode == 0
    ver = subprocess.run(
        [sys.executable, "-m", "hfoct", "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert ver.returncode == 0
    assert "hfoct" in ver.stdout

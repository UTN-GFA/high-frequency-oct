"""Tests of the logging setup and of the F0 entry point."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from hfoct.__main__ import main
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


def test_main_with_sim_exits_cleanly(
    user_data: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """``hfoct --sim`` logs the F4 notice and returns 0."""
    with caplog.at_level(logging.INFO):
        assert main(["--sim"]) == 0
    assert "F4" in caplog.text
    assert (user_data / "hfoct" / "logs" / LOG_FILE_NAME).exists()

"""Helpers of the spectrometer tests: a recording listener and a thread runner."""

import threading
import time
from collections.abc import Callable
from typing import Any

# Upper bound of every wait on another thread. Tests normally finish in
# milliseconds; this only limits how long a broken test hangs.
JOIN_TIMEOUT_S = 5.0


class Recorder:
    """Listener that records every callback of the controller, in order."""

    def __init__(self) -> None:
        """Start with no events."""
        self.events: list[tuple[str, tuple[Any, ...]]] = []
        self._lock = threading.Lock()

    def _record(self, name: str, *args: Any) -> None:  # noqa: ANN401
        with self._lock:
            self.events.append((name, args))

    def on_state(self, state: object) -> None:
        """Record a state change."""
        self._record("on_state", state)

    def on_info(self, info: object) -> None:
        """Record new info."""
        self._record("on_info", info)

    def on_settings(self, settings: object) -> None:
        """Record applied settings."""
        self._record("on_settings", settings)

    def on_owner(self, owner: object) -> None:
        """Record an owner change."""
        self._record("on_owner", owner)

    def on_preemption_requested(self, owner: object) -> None:
        """Record a preemption request."""
        self._record("on_preemption_requested", owner)

    def on_settings_locked(self, locked: object) -> None:
        """Record a lock change."""
        self._record("on_settings_locked", locked)

    def on_warning(self, message: object) -> None:
        """Record a warning."""
        self._record("on_warning", message)

    def values(self, name: str) -> list[Any]:
        """Return the first argument of every event called ``name``."""
        with self._lock:
            return [args[0] for event, args in self.events if event == name]


class Worker:
    """Run a function in a daemon thread and collect its result or exception."""

    def __init__(self, target: Callable[[], Any]) -> None:
        """Start ``target`` in a new thread."""
        self._target = target
        self._result: Any = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._result = self._target()
        except BaseException as error:  # noqa: BLE001
            self._error = error

    def done(self) -> bool:
        """Whether the function returned or raised."""
        return not self._thread.is_alive()

    def wait(self, timeout_s: float = JOIN_TIMEOUT_S) -> None:
        """Wait for the thread, failing the test if it does not finish.

        Raises:
            AssertionError: If the thread is still alive after ``timeout_s``.

        """
        self._thread.join(timeout_s)
        if self._thread.is_alive():
            msg = f"the worker did not finish in {timeout_s} s"
            raise AssertionError(msg)

    def result(self, timeout_s: float = JOIN_TIMEOUT_S) -> Any:  # noqa: ANN401
        """Return the result, re-raising the exception of the thread.

        Raises:
            BaseException: Whatever the function raised.

        """
        self.wait(timeout_s)
        if self._error is not None:
            raise self._error
        return self._result

    def error(self, timeout_s: float = JOIN_TIMEOUT_S) -> BaseException | None:
        """Return the exception raised by the function, or ``None``."""
        self.wait(timeout_s)
        return self._error


def wait_until(
    condition: Callable[[], bool], timeout_s: float = JOIN_TIMEOUT_S
) -> None:
    """Spin until ``condition()`` is true.

    Raises:
        AssertionError: If it is still false after ``timeout_s``.

    """
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            msg = f"condition not met in {timeout_s} s"
            raise AssertionError(msg)
        time.sleep(0.001)

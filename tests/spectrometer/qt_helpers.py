"""Qt helpers of the session tests: a signal log and simulator doubles."""

import threading
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot

from hfoct.spectrometer import SimulatedDriver, SpectrometerSession

# Upper bound of every wait in a Qt test, in ms. Tests normally finish in
# milliseconds; this only limits how long a broken test hangs.
WAIT_MS = 5000

SESSION_SIGNALS = (
    "stateChanged",
    "camerasChanged",
    "infoChanged",
    "settingsChanged",
    "ownerChanged",
    "preemptionRequested",
    "settingsLockedChanged",
    "errorOccurred",
)


class _Sink(QObject):
    """Receiver of one signal; it lives in the test thread, so delivery is queued.

    It shares the entry list instead of pointing to the log: a reference cycle
    would leave the QObject to the cyclic collector, which may run in any
    thread.
    """

    def __init__(self, name: str, entries: list, lock: threading.Lock) -> None:
        super().__init__()
        self._name = name
        self._entries = entries
        self._lock = lock

    @Slot(object)
    def receive(self, value: object) -> None:
        main = QThread.currentThread() == self.thread()
        with self._lock:
            self._entries.append((self._name, value, main))


class SignalLog:
    """Records the signals of a QObject in the order the test thread receives them.

    Every entry is ``(name, value, in_main_thread)``.
    """

    def __init__(self, source: QObject, names: tuple[str, ...]) -> None:
        """Connect to each signal in ``names`` of ``source``."""
        self.entries: list[tuple[str, Any, bool]] = []
        self._lock = threading.Lock()
        self._sinks = []
        for name in names:
            sink = _Sink(name, self.entries, self._lock)
            getattr(source, name).connect(sink.receive)
            self._sinks.append(sink)

    def values(self, name: str) -> list[Any]:
        """Return the values of every signal called ``name``, in order."""
        with self._lock:
            return [value for entry, value, _ in self.entries if entry == name]

    def names(self) -> list[str]:
        """Return the names of the recorded signals, in order."""
        with self._lock:
            return [name for name, _, _ in self.entries]

    def all_in_main_thread(self) -> bool:
        """Whether every slot ran in the test (interface) thread."""
        with self._lock:
            return all(main for _, _, main in self.entries)


class GatedDriver(SimulatedDriver):
    """Simulator whose ``list_cameras()`` waits for a gate.

    It keeps the I/O thread busy, so the panel requests queue up behind it.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Create the simulator with the gate open."""
        super().__init__(*args, **kwargs)
        self.gate = threading.Event()
        self.gate.set()
        self.waiting = threading.Event()

    def list_cameras(self) -> list[str]:
        """Wait for the gate, then list."""
        self.waiting.set()
        self.gate.wait(WAIT_MS / 1000)
        return super().list_cameras()


def connect_session(qtbot: Any, session: SpectrometerSession) -> None:  # noqa: ANN401
    """Connect to the simulator and wait until ``CONNECTED``."""
    session.connect_camera("sim")
    qtbot.waitUntil(
        lambda: session.state is SpectrometerSession.State.CONNECTED, timeout=WAIT_MS
    )


class Emitter(QObject):
    """A stand-in for ``SpectrometerSession`` with only ``info`` and ``infoChanged``."""

    infoChanged = Signal(object)

    def __init__(self) -> None:
        """Start without a spectrometer."""
        super().__init__()
        self.info = None

    def set_info(self, info: object) -> None:
        """Change ``info`` and emit ``infoChanged``."""
        self.info = info
        self.infoChanged.emit(info)

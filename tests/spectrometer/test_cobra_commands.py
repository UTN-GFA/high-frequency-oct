"""Tests of CobraDriver against a fake grabber: command order and answers (A3, A4)."""

import logging
import subprocess
import sys
from collections import namedtuple

import numpy as np
import pytest

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    CobraDriver,
    CommandRejectedError,
    CommunicationError,
    SensorSettings,
    SpectrometerController,
    SpectrometerError,
)
from hfoct.spectrometer.cobra import UNIDENTIFIED_MODEL
from hfoct.spectrometer.driver import configuration_commands

FramesStatus = namedtuple(
    "FramesStatus", ["acquired", "unread", "skipped", "buffer_size"]
)
DeviceInfo = namedtuple("DeviceInfo", ["serial_number", "interface"])

L = 100
P = 2048
FULL_SEQUENCE = [
    "lsc 0\r",
    "gain 187\r",
    "offset 255\r",
    "int 1\r",
    "ltm 100\r",
    "int 90\r",
    "lsc 1\r",
]


class FakeGrabberError(Exception):
    """Stands for IMAQError."""


class FakeTimeoutError(FakeGrabberError):
    """Stands for IMAQTimeoutError."""


class FakeGrabber:
    r"""GrabberPort that records serial commands and answers ``<ok>`` or ``<err>``.

    ``answers`` maps a command (without ``\r``) to its raw answer, or to
    ``None`` for no answer. Unlisted commands get ``<ok>``; the identification
    (an empty command) gets ``Cobra SRC``.
    """

    Error = FakeGrabberError
    TimeoutError = FakeTimeoutError

    def __init__(
        self,
        answers: dict[str, bytes | None] | None = None,
        *,
        attributes: dict[str, float] | None = None,
        dimensions: tuple[int, int] = (L, P),
        max_buffer: int = 10_000,
    ) -> None:
        """Create the fake with its answers and grabber attributes."""
        self.answers: dict[str, bytes | None] = {"": b"Cobra SRC\r\n"}
        self.answers.update(answers or {})
        self.default_answer: bytes | None = b"<ok>\r\n"
        self.attributes = {
            "BITSPERPIXEL": 12,
            "BYTESPERPIXEL": 2,
            "FRAMEWAIT_MSEC": 1000,
            "LOST_FRAMES": 0,
        }
        self.attributes.update(attributes or {})
        self.dimensions = dimensions
        self.max_buffer = max_buffer
        self.written: list[str] = []
        self.calls: list[tuple[object, ...]] = []
        self.flushes = 0
        self.closed = False
        self.acquired = 0
        self.buffer_size = 0
        self.running = False
        self._pending: bytes | None = None

    # serial
    def serial_flush(self) -> None:
        """Discard pending input."""
        self.flushes += 1
        self._pending = None

    def serial_write(self, msg: str | bytes, timeout: float = 3.0) -> int:
        """Record the command and prepare its answer."""
        text = msg.decode() if isinstance(msg, bytes) else msg
        self.written.append(text)
        self._pending = self.answers.get(text.rstrip("\r"), self.default_answer)
        return len(text)

    def serial_readline(self, timeout: float = 3.0) -> bytes:
        """Return the prepared answer or time out."""
        answer, self._pending = self._pending, None
        if answer is None:
            raise FakeTimeoutError
        return answer

    # acquisition
    def setup_acquisition(self, mode: str = "sequence", nframes: int = 100) -> None:
        """Allocate a ring, trimmed as pylablib does."""
        self.calls.append(("setup_acquisition", mode, nframes))
        self.buffer_size = min(nframes, self.max_buffer)

    def set_frame_format(self, fmt: str) -> None:
        """Record the frame format."""
        self.calls.append(("set_frame_format", fmt))

    def start_acquisition(self) -> None:
        """Start with counters at 0."""
        self.calls.append(("start_acquisition",))
        self.acquired = 0
        self.running = True

    def stop_acquisition(self) -> None:
        """Stop."""
        self.calls.append(("stop_acquisition",))
        self.running = False

    def clear_acquisition(self) -> None:
        """Free the ring."""
        self.calls.append(("clear_acquisition",))

    def wait_for_frame(
        self, since: str = "lastread", nframes: int = 1, timeout: float | None = 20.0
    ) -> None:
        """Never gets a new frame by itself: always times out."""
        self.calls.append(("wait_for_frame", since, nframes, timeout))
        raise FakeTimeoutError

    def get_frames_status(self) -> FramesStatus:
        """Return the counters."""
        return FramesStatus(self.acquired, 0, 0, self.buffer_size)

    def read_multiple_images(
        self,
        rng: tuple[int, int] | None = None,
        missing_frame: str = "skip",
        return_rng: bool = False,
    ) -> tuple[list[np.ndarray] | None, tuple[int, int] | None]:
        """Return chunks whose pixels hold the block index."""
        self.calls.append(("read_multiple_images", rng, missing_frame, return_rng))
        if not self.running or rng is None:
            return None, None
        start = max(rng[0], self.acquired - self.buffer_size)
        stop = min(rng[1], self.acquired)
        chunks = []
        if stop > start:
            first = np.full((1, L, P), start, dtype="<u2")
            chunks.append(first)
            if stop > start + 1:
                rest = np.arange(start + 1, stop, dtype="<u2")[:, None, None]
                chunks.append(np.broadcast_to(rest, (stop - start - 1, L, P)).copy())
        return chunks, (start, max(start, stop))

    # attributes
    def get_data_dimensions(self) -> tuple[int, int]:
        """Return (rows, columns) = (L, P)."""
        return self.dimensions

    def get_grabber_attribute_value(self, attr: str, default: object = None) -> object:
        """Return an attribute or the default."""
        if attr in self.attributes:
            return self.attributes[attr]
        if default is None:
            raise FakeGrabberError(attr)
        return default

    def get_device_info(self) -> DeviceInfo:
        """Return the board serial and interface."""
        return DeviceInfo("01ABCDEF", "1433")

    def close(self) -> None:
        """Close."""
        self.closed = True


def make_driver(grabber: FakeGrabber) -> CobraDriver:
    """Build a CobraDriver that opens ``grabber``."""
    return CobraDriver(
        open_grabber=lambda camera_id: grabber, list_grabbers=lambda: ["img0"]
    )


@pytest.fixture
def grabber() -> FakeGrabber:
    """A fake grabber that answers <ok> to everything."""
    return FakeGrabber()


@pytest.fixture
def opened(grabber: FakeGrabber) -> CobraDriver:
    """A CobraDriver already opened on the fake grabber."""
    driver = make_driver(grabber)
    driver.open("img0")
    grabber.written.clear()
    return driver


def test_open_identifies_and_initializes(grabber: FakeGrabber) -> None:
    r"""A4: \r, init, lsc 0, ats 0, flushing before each command."""
    identity = make_driver(grabber).open("img0")
    assert grabber.written == ["\r", "init\r", "lsc 0\r", "ats 0\r"]
    assert grabber.flushes == len(grabber.written)
    assert identity.model == "Cobra SRC"
    assert identity.camera_id == "img0"
    assert identity.lines_per_frame == L
    assert identity.n_pixels == P
    assert identity.bits_per_pixel == 12
    assert identity.bytes_per_pixel == 2
    assert identity.grabber_serial == "01ABCDEF"


def test_open_without_identification(caplog: pytest.LogCaptureFixture) -> None:
    r"""No answer to \r leaves the model unidentified, with a warning."""
    grabber = FakeGrabber({"": None})
    with caplog.at_level(logging.WARNING):
        identity = make_driver(grabber).open("img0")
    assert identity.model == UNIDENTIFIED_MODEL
    assert "init\r" in grabber.written
    assert any("identificación" in r.getMessage() for r in caplog.records)


def test_open_failure_is_a_communication_error() -> None:
    """An IMAQ error opening the grabber is wrapped, reminding the boot time."""

    def fail(camera_id: str) -> FakeGrabber:
        raise FakeGrabberError(camera_id)

    driver = CobraDriver(open_grabber=fail)
    with pytest.raises(CommunicationError, match="30 s") as excinfo:
        driver.open("img0")
    assert isinstance(excinfo.value.__cause__, FakeGrabberError)


def test_init_rejected_closes_the_grabber() -> None:
    """If init answers <err>, open fails and the grabber is closed."""
    grabber = FakeGrabber({"init": b"<err>\r\n"})
    with pytest.raises(CommandRejectedError) as excinfo:
        make_driver(grabber).open("img0")
    assert excinfo.value.command == "init"
    assert grabber.closed


def test_configure_unknown_state_sends_everything(
    opened: CobraDriver, grabber: FakeGrabber
) -> None:
    """configure(None, …) sends every field, with int through the pivot int 1."""
    assert opened.configure(None, DEFAULT_SETTINGS) == DEFAULT_SETTINGS
    assert grabber.written == FULL_SEQUENCE


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        # ltm grows: ltm first.
        (SensorSettings(187, 255, 500, 1000), ["ltm 1000", "int 500"]),
        # ltm shrinks: int first.
        (SensorSettings(187, 255, 23, 25), ["int 23", "ltm 25"]),
        # Only one changes.
        (SensorSettings(187, 255, 50, 100), ["int 50"]),
        (SensorSettings(187, 255, 90, 200), ["ltm 200"]),
        # gain and offset only when they change.
        (SensorSettings(194, 255, 90, 100), ["gain 194"]),
        (SensorSettings(194, 0, 90, 100), ["gain 194", "offset 0"]),
    ],
)
def test_configure_orders_the_commands(
    opened: CobraDriver,
    grabber: FakeGrabber,
    target: SensorSettings,
    expected: list[str],
) -> None:
    """A3: lsc 0, changed fields with int/ltm ordered, lsc 1."""
    opened.configure(DEFAULT_SETTINGS, target)
    assert grabber.written == [f"{c}\r" for c in ["lsc 0", *expected, "lsc 1"]]


def test_command_plan_keeps_the_rule_in_intermediate_states() -> None:
    """The rule int <= ltm − 2 holds after every command of the plan."""
    settings = [
        SensorSettings(0, 0, 1, 25),
        SensorSettings(0, 0, 23, 25),
        SensorSettings(0, 0, 998, 1000),
        SensorSettings(0, 0, 32_767, 65_535),
        SensorSettings(0, 0, 90, 100),
    ]
    for current in settings:
        for target in settings:
            registers = {
                "int": current.integration_time_us,
                "ltm": current.line_time_us,
            }
            for name, value in configuration_commands(current, target):
                registers[name] = value
                assert registers["int"] <= registers["ltm"] - 2, (current, target)


def test_err_answer_raises_command_rejected(
    opened: CobraDriver, grabber: FakeGrabber
) -> None:
    """<err> stops the sequence with CommandRejectedError naming the command."""
    grabber.answers["int 50"] = b"<err>\r\n"
    with pytest.raises(CommandRejectedError) as excinfo:
        opened.configure(DEFAULT_SETTINGS, SensorSettings(187, 255, 50, 100))
    assert excinfo.value.command == "int 50"
    assert grabber.written == ["lsc 0\r", "int 50\r"]


@pytest.mark.parametrize("answer", [b"???\r\n", b"", None])
def test_bad_or_missing_answer_is_a_communication_error(
    opened: CobraDriver, grabber: FakeGrabber, answer: bytes | None
) -> None:
    """Anything but <ok>/<err>, or no answer, is CommunicationError."""
    grabber.answers["gain 194"] = answer
    with pytest.raises(CommunicationError) as excinfo:
        opened.configure(DEFAULT_SETTINGS, SensorSettings(194, 255, 90, 100))
    assert not isinstance(excinfo.value, CommandRejectedError)


def make_controller(grabber: FakeGrabber) -> SpectrometerController:
    """Connect a controller through CobraDriver to the fake grabber."""
    controller = SpectrometerController(make_driver(grabber))
    controller.connect("img0", DEFAULT_SETTINGS)
    grabber.written.clear()
    return controller


def test_connect_sequence_through_the_controller(grabber: FakeGrabber) -> None:
    """A4 end to end: identify, init, lsc 0, ats 0 and the full A3 sequence."""
    controller = SpectrometerController(make_driver(grabber))
    info = controller.connect("img0", DEFAULT_SETTINGS)
    assert grabber.written == ["\r", "init\r", "lsc 0\r", "ats 0\r", *FULL_SEQUENCE]
    assert info.model == "Cobra SRC"
    assert info.grabber_serial == "01ABCDEF"
    controller.shutdown(timeout_s=1.0)
    assert grabber.written[-1] == "lsc 0\r"
    assert grabber.closed


def test_restore_after_err(grabber: FakeGrabber) -> None:
    """A failed command restores the last good settings and re-raises."""
    controller = make_controller(grabber)
    grabber.answers["int 40"] = b"<err>\r\n"
    with controller.reserve("acquisition", lock_settings=True) as reservation:
        with pytest.raises(CommandRejectedError):
            reservation.apply_settings(SensorSettings(187, 255, 40, 50))
    assert grabber.written == ["lsc 0\r", "int 40\r", *FULL_SEQUENCE]
    assert controller.settings == DEFAULT_SETTINGS
    assert controller.state is SpectrometerController.State.CONNECTED
    controller.shutdown(timeout_s=1.0)


def test_failed_restore_faults(grabber: FakeGrabber) -> None:
    """If the restoration fails too, the controller goes to FAULTED."""
    controller = make_controller(grabber)
    grabber.answers["int 40"] = b"<err>\r\n"
    grabber.answers["gain 187"] = None
    with pytest.raises(CommandRejectedError) as excinfo:
        controller.apply_requested(SensorSettings(187, 255, 40, 50))
    assert any("FAULTED" in note for note in excinfo.value.__notes__)
    assert controller.state is SpectrometerController.State.FAULTED
    controller.disconnect()
    assert controller.state is SpectrometerController.State.DISCONNECTED
    assert grabber.closed


@pytest.mark.parametrize(
    ("dimensions", "attributes"),
    [((L, 1024), {}), ((L, P), {"BYTESPERPIXEL": 1})],
)
def test_unexpected_camera_file_is_rejected(
    dimensions: tuple[int, int], attributes: dict[str, float]
) -> None:
    """P ≠ 2048 or BYTESPERPIXEL ≠ 2 fail the connection and close the grabber."""
    grabber = FakeGrabber(dimensions=dimensions, attributes=attributes)
    controller = SpectrometerController(make_driver(grabber))
    with pytest.raises(SpectrometerError, match="Archivo de cámara inesperado"):
        controller.connect("img0")
    assert controller.state is SpectrometerController.State.DISCONNECTED
    assert grabber.closed


def test_short_framewait_warns(caplog: pytest.LogCaptureFixture) -> None:
    """FRAMEWAIT_MSEC < 500 ms is logged as a warning (IMAQ.py:108)."""
    grabber = FakeGrabber(attributes={"FRAMEWAIT_MSEC": 100})
    with caplog.at_level(logging.WARNING):
        make_driver(grabber).open("img0")
    assert any("FRAMEWAIT_MSEC" in r.getMessage() for r in caplog.records)


def test_long_block_warns_about_framewait(
    opened: CobraDriver, grabber: FakeGrabber, caplog: pytest.LogCaptureFixture
) -> None:
    """H6: a block longer than FRAMEWAIT_MSEC is logged when the ring starts."""
    opened.configure(None, SensorSettings(187, 255, 90, 65_535))
    with caplog.at_level(logging.WARNING):
        opened.start_acquisition(8)
    assert any("H6" in r.getMessage() for r in caplog.records)


def test_start_uses_the_sequence_ring_and_chunks(
    opened: CobraDriver, grabber: FakeGrabber
) -> None:
    """The ring is "sequence" with "chunks", and its real size is returned."""
    grabber.max_buffer = 300
    assert opened.start_acquisition(500) == 300
    assert grabber.calls[:3] == [
        ("setup_acquisition", "sequence", 500),
        ("set_frame_format", "chunks"),
        ("start_acquisition",),
    ]
    opened.stop_acquisition()
    assert grabber.calls[-2:] == [("stop_acquisition",), ("clear_acquisition",)]


def test_poll_waits_only_without_new_blocks(
    opened: CobraDriver, grabber: FakeGrabber
) -> None:
    """poll() returns at once when m grew; otherwise it waits with since="now"."""
    opened.start_acquisition(10)
    grabber.acquired = 3
    assert opened.poll(0.1) == 3
    assert not [c for c in grabber.calls if c[0] == "wait_for_frame"]
    assert opened.poll(0.1) == 3
    assert grabber.calls[-1] == ("wait_for_frame", "now", 1, 0.1)
    assert opened.poll(0.0) == 3
    assert grabber.calls[-1] == ("wait_for_frame", "now", 1, 0.1)


def test_read_stacks_the_chunks(opened: CobraDriver, grabber: FakeGrabber) -> None:
    """Chunks (n, L, P) become (n·L, P) uint16, starting at the returned range."""
    opened.start_acquisition(10)
    grabber.acquired = 15
    raw = opened.read(2, 8)
    assert grabber.calls[-1] == ("read_multiple_images", (2, 8), "skip", True)
    assert raw.first_frame == 5  # blocks 2–4 were already overwritten
    assert raw.lines.shape == (3 * L, P)
    assert raw.lines.dtype == np.uint16
    assert raw.lines.flags.c_contiguous
    np.testing.assert_array_equal(raw.lines[::L, 0], [5, 6, 7])


def test_read_without_acquisition(opened: CobraDriver) -> None:
    """Reading a stopped grabber is a CommunicationError."""
    with pytest.raises(CommunicationError):
        opened.read(0, 1)


def test_close_is_idempotent_and_never_raises(
    opened: CobraDriver, grabber: FakeGrabber
) -> None:
    """close() sends lsc 0, closes, and swallows the errors of each step."""

    def broken_close() -> None:
        raise FakeGrabberError

    grabber.close = broken_close  # type: ignore[method-assign]
    opened.close()
    opened.close()
    assert grabber.written == ["lsc 0\r"]
    assert opened.grabber is None


def test_grabber_lost_frames(opened: CobraDriver, grabber: FakeGrabber) -> None:
    """LOST_FRAMES is read from the grabber; 0 when closed."""
    grabber.attributes["LOST_FRAMES"] = 4
    assert opened.grabber_lost_frames() == 4
    opened.close()
    assert opened.grabber_lost_frames() == 0


def test_list_cameras_wraps_errors() -> None:
    """A missing NI-IMAQ is a CommunicationError."""

    def fail() -> list[str]:
        raise OSError("niimaq.dll")

    assert CobraDriver(list_grabbers=lambda: ["img0"]).list_cameras() == ["img0"]
    with pytest.raises(CommunicationError):
        CobraDriver(list_grabbers=fail).list_cameras()


def test_pylablib_is_not_imported_by_the_package() -> None:
    """Importing the package and creating a CobraDriver does not load pylablib."""
    code = (
        "import sys; import hfoct.spectrometer as s; s.CobraDriver(); "
        "sys.exit(1 if 'pylablib' in sys.modules else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False, timeout=60)
    assert result.returncode == 0


def test_closed_driver_refuses_commands() -> None:
    """Commands on a closed driver are CommunicationError."""
    driver = make_driver(FakeGrabber())
    with pytest.raises(CommunicationError):
        driver.configure(None, DEFAULT_SETTINGS)
    with pytest.raises(CommunicationError):
        driver.poll(0.0)

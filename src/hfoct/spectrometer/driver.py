"""Driver interfaces (``Protocol``) and the command plan of A3.

``SpectrometerDriver`` works at the level of the device: open, configure, and
read blocks from the ring. ``CobraDriver`` implements it on top of a
``GrabberPort`` (the part of pylablib's ``IMAQCamera`` it uses) and
``SimulatedDriver`` emulates it. Neither is thread safe: the controller always
calls them with the driver lock held.
"""

from typing import Any, Protocol

from hfoct.spectrometer.settings import INTEGRATION_TIME_RANGE_US, SensorSettings
from hfoct.spectrometer.timing import Clock
from hfoct.spectrometer.types import DeviceIdentity, RawBlock

# Integration time that satisfies ``int <= ltm - 2`` with any valid ``ltm``
# (>= 25 µs). Sent first when the state of the device is unknown.
PIVOT_INTEGRATION_TIME_US = INTEGRATION_TIME_RANGE_US[0]


def configuration_commands(
    current: SensorSettings | None, target: SensorSettings
) -> list[tuple[str, int]]:
    """Plan the serial commands of steps 2 to 5 of A3.

    The manual asks for ``lsc 0`` before changing ``int``, ``gain`` or
    ``offset``, and for setting ``ltm`` while not scanning (Manual Cobra §1.4
    and §2.3). ``int`` and ``ltm`` are ordered so that ``int <= ltm − 2`` also
    holds in the intermediate state:

    - if ``ltm`` grows, ``ltm`` goes first: ``int_old <= ltm_old − 2 <= ltm_new − 2``;
    - if ``ltm`` shrinks, ``int`` goes first: ``int_new <= ltm_new − 2 < ltm_old − 2``.

    With ``current=None`` (connection or restoration) the state of the device
    is unknown, so every field is sent and ``int`` goes through the pivot
    ``int 1``, valid with any ``ltm``: ``int 1``, ``ltm``, ``int``.

    Args:
        current: Settings the device has now, or ``None`` if unknown.
        target: Settings to reach.

    Returns:
        ``(command, value)`` pairs, from ``("lsc", 0)`` to ``("lsc", 1)``.

    """
    commands: list[tuple[str, int]] = [("lsc", 0)]
    if current is None:
        commands += [("gain", target.gain), ("offset", target.offset)]
        if target.integration_time_us != PIVOT_INTEGRATION_TIME_US:
            commands.append(("int", PIVOT_INTEGRATION_TIME_US))
        commands += [
            ("ltm", target.line_time_us),
            ("int", target.integration_time_us),
        ]
    else:
        if target.gain != current.gain:
            commands.append(("gain", target.gain))
        if target.offset != current.offset:
            commands.append(("offset", target.offset))
        new_int = ("int", target.integration_time_us)
        new_ltm = ("ltm", target.line_time_us)
        int_changes = target.integration_time_us != current.integration_time_us
        ltm_changes = target.line_time_us != current.line_time_us
        if int_changes and ltm_changes:
            if target.line_time_us >= current.line_time_us:
                commands += [new_ltm, new_int]
            else:
                commands += [new_int, new_ltm]
        elif int_changes:
            commands.append(new_int)
        elif ltm_changes:
            commands.append(new_ltm)
    commands.append(("lsc", 1))
    return commands


class SpectrometerDriver(Protocol):
    """Device-level access to the spectrometer and its ring buffer.

    It is not thread safe: :class:`SpectrometerController` calls it with the
    driver lock held. Block indices count from 0 since the last
    :meth:`start_acquisition`.
    """

    @property
    def clock(self) -> Clock:
        """Clock of the block completion (``perf_counter`` on hardware)."""
        ...

    def list_cameras(self) -> list[str]:
        """Return the available camera identifiers."""
        ...

    def open(self, camera_id: str) -> DeviceIdentity:
        """Open, identify and ``init`` the device, without applying settings."""
        ...

    def close(self) -> None:
        """Stop and close everything. Idempotent; logs errors instead of raising."""
        ...

    def configure(
        self, current: SensorSettings | None, target: SensorSettings
    ) -> SensorSettings:
        """Send :func:`configuration_commands` and return the applied settings.

        Requires the grabber stopped. Raises at the first failing command
        (``CommandRejectedError`` or ``CommunicationError``); the controller
        restores the last good settings with ``configure(None, last_good)``.
        """
        ...

    def start_acquisition(self, buffer_frames: int) -> int:
        """Start a new ring with block indices from 0; return its real size."""
        ...

    def stop_acquisition(self) -> None:
        """Stop the grabber and free the ring. Idempotent."""
        ...

    def poll(self, timeout_s: float) -> int:
        """Return ``m``, the complete blocks since the start.

        Returns at once if ``m`` grew since the previous call; otherwise waits
        up to ``timeout_s`` for a new block. Never raises on timeout;
        ``poll(0)`` reads ``m`` without waiting.
        """
        ...

    def read(self, first: int, stop: int) -> RawBlock:
        """Copy blocks ``[first, stop)`` that are still in the ring.

        Blocks already overwritten are skipped: ``RawBlock.first_frame`` can be
        larger than ``first``.
        """
        ...

    def grabber_lost_frames(self) -> int:
        """Return the grabber's own lost-frame counter, cumulative."""
        ...


class GrabberPort(Protocol):
    """Subset of ``pylablib.devices.IMAQ.IMAQCamera`` used by ``CobraDriver``.

    Attributes:
        Error: Base exception class of the grabber (``IMAQError``).
        TimeoutError: Timeout exception class (``IMAQTimeoutError``).

    """

    Error: type[Exception]
    TimeoutError: type[Exception]

    def serial_write(self, msg: str | bytes, timeout: float = 3.0) -> Any:
        """Write to the Camera Link serial port."""
        ...

    def serial_readline(self, timeout: float = 3.0) -> bytes | str:
        """Read up to the terminator set in the camera file."""
        ...

    def serial_flush(self) -> None:
        """Discard pending serial input."""
        ...

    def setup_acquisition(self, mode: str = "sequence", nframes: int = 100) -> Any:
        """Allocate the buffers (``"sequence"`` is the continuous ring)."""
        ...

    def set_frame_format(self, fmt: str) -> Any:
        """Choose the format of the returned frames (``"chunks"``)."""
        ...

    def start_acquisition(self) -> None:
        """Start the acquisition; frame counters restart from 0."""
        ...

    def stop_acquisition(self) -> None:
        """Stop the acquisition."""
        ...

    def clear_acquisition(self) -> None:
        """Free the buffers."""
        ...

    def wait_for_frame(
        self, since: str = "lastread", nframes: int = 1, timeout: float | None = 20.0
    ) -> Any:
        """Wait for new frames; raises ``TimeoutError`` on timeout."""
        ...

    def get_frames_status(self) -> Any:
        """Return ``(acquired, unread, skipped, buffer_size)``."""
        ...

    def read_multiple_images(
        self,
        rng: tuple[int, int] | None = None,
        missing_frame: str = "skip",
        return_rng: bool = False,
    ) -> Any:
        """Read frames ``rng``; with ``return_rng`` also the range returned."""
        ...

    def get_data_dimensions(self) -> tuple[int, int]:
        """Return ``(rows, columns)``: ``(L, P)`` with the default indexing."""
        ...

    def get_grabber_attribute_value(self, attr: str, default: Any = None) -> Any:
        """Read an ``IMG_ATTR_*`` attribute."""
        ...

    def get_device_info(self) -> Any:
        """Return ``(serial_number, interface)`` of the board."""
        ...

    def close(self) -> None:
        """Close the grabber."""
        ...

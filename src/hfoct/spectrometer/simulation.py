"""Simulator of the Cobra 2048 behind the ``SpectrometerDriver`` protocol (A9).

- **Clock.** Injected: the host clock by default, or :class:`VirtualClock` in
  tests. With ``t0`` taken in ``start_acquisition``,
  ``m = floor((clock − t0) / (L · T))``. The ring has the IMAQ semantics: what
  is not read in time is overwritten. Blocks are generated when read.
- **Signal.** ``I_n(p) = base + A · (int / 90 µs) · S(k_p) · [1 + V · cos(k_p ·
  OPD(t_n))] + noise``, rounded to ``uint16`` and clipped to
  ``[0, 2^bit_depth − 1]`` to emulate saturation. ``k_p = 2π / λ_p``, ``S`` is
  a Gaussian in k and ``OPD(t) = OPD₀ − β · sin(2π f t)`` is an optical path
  difference in nm (not a depth), evaluated at the clock time ``t_n`` of the
  end of line ``n``.
- **Not modelled.** ``gain`` and ``offset``, whose effect on the device is not
  documented (open topic H8).
- **Manual rules.** Configuring while scanning, with the acquisition running,
  before ``init`` or breaking ``int <= ltm − 2`` raises ``AssertionError``, to
  catch controller bugs in tests.
- **Fault injection.** :meth:`SimulatedDriver.inject` with a :class:`Fault`.
"""

import enum
import functools
import logging
import math
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from hfoct.spectrometer.calibration import default_calibration
from hfoct.spectrometer.driver import configuration_commands
from hfoct.spectrometer.errors import CommandRejectedError, CommunicationError
from hfoct.spectrometer.settings import (
    BIT_DEPTH_MAX_RATE_HZ,
    MIN_DEAD_TIME_US,
    N_PIXELS,
    US_PER_S,
    SensorSettings,
)
from hfoct.spectrometer.timing import SYSTEM_CLOCK, Clock
from hfoct.spectrometer.types import DeviceIdentity, RawBlock

logger = logging.getLogger(__name__)

SIM_CAMERA_ID = "sim"
SIM_MODEL = "Cobra SRC (simulado)"
SIM_LINES_PER_FRAME = 100
SIM_BITS_PER_PIXEL = 12
SIM_BYTES_PER_PIXEL = 2
# Registers after ``init``, as in Getting Started p. 11 (gain 100, offset 0,
# int 90, ltm 100). Only used to check the manual rules.
_INIT_REGISTERS = {"gain": 100, "offset": 0, "int": 90, "ltm": 100, "ats": 0, "lsc": 0}
# Tolerance, in blocks, of ``floor((now − t0) / block)``: a clock that slept
# exactly to a block boundary must see that block.
_BLOCK_EPSILON = 1e-9
# The default pylablib ring is bounded by the driver; this is generous.
DEFAULT_MAX_BUFFER_FRAMES = 1_000_000


def _default_coefficients() -> tuple[float, ...]:
    return default_calibration().coefficients_nm


class VirtualClock:
    """Manual clock for tests: ``sleep`` advances the time instead of waiting.

    It is thread safe. ``sleep`` yields the GIL (``time.sleep(0)``) so other
    threads progress while one of them "waits".
    """

    def __init__(self, start_s: float = 0.0) -> None:
        """Create the clock.

        Args:
            start_s: Initial time in seconds.

        """
        self._now = float(start_s)
        self._lock = threading.Lock()

    def now(self) -> float:
        """Return the virtual time.

        Returns:
            Seconds since the virtual origin.

        """
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        """Move the time forward.

        Args:
            seconds: Non-negative amount to add.

        Raises:
            ValueError: If ``seconds`` is negative.

        """
        if seconds < 0:
            msg = f"a clock cannot go back: {seconds}"
            raise ValueError(msg)
        with self._lock:
            self._now += seconds

    def sleep(self, seconds: float) -> None:
        """Advance the time by ``seconds`` (if positive) and yield the GIL.

        Args:
            seconds: Time to "wait".

        """
        if seconds > 0:
            self.advance(seconds)
        time.sleep(0)


@functools.lru_cache(maxsize=8)
def _spectral_axis(
    coefficients: tuple[float, ...], n_pixels: int, width_fraction: float
) -> tuple[np.ndarray, np.ndarray]:
    wavelength = np.polynomial.polynomial.polyval(
        np.arange(n_pixels, dtype=np.float64), np.asarray(coefficients)
    )
    wavenumber = 2 * np.pi / wavelength
    center = wavenumber.mean()
    width = width_fraction * (wavenumber.max() - wavenumber.min())
    envelope = np.exp(-(((wavenumber - center) / width) ** 2))
    wavenumber.flags.writeable = False
    envelope.flags.writeable = False
    return wavenumber, envelope


def _bit_depth(line_time_us: int) -> int:
    for depth, max_rate_hz in BIT_DEPTH_MAX_RATE_HZ:
        if US_PER_S <= max_rate_hz * line_time_us:
            return depth
    return BIT_DEPTH_MAX_RATE_HZ[-1][0]


@dataclass(frozen=True)
class SimulationModel:
    """Physics of the simulated interferometer (A9).

    The default motion (300 µm, 50 µm, 0.4 Hz) comes from the previous
    simulator; they are test parameters, not data of the setup, and they are
    OPD values.

    Attributes:
        coefficients_nm: Pixel to wavelength polynomial of the simulated
            device; ``None`` uses the packaged default calibration.
        base_counts: Pedestal added to every pixel, in counts.
        amplitude_counts: Source amplitude ``A`` at the reference integration
            time, in counts.
        reference_integration_us: Integration time at which the amplitude is
            ``A`` (90 µs).
        visibility: Fringe visibility ``V``, 0 to 1.
        source_width_fraction: 1/e half width of the Gaussian ``S(k)``, as a
            fraction of the k span of the detector (0.3 gives a FWHM of
            0.50 · Δk).
        mean_opd_nm: ``OPD₀``, in nm.
        modulation_amplitude_nm: ``β``, in nm.
        modulation_frequency_hz: ``f``, in Hz.
        noise_counts: Standard deviation of the additive Gaussian noise; 0
            disables it.

    """

    coefficients_nm: tuple[float, ...] | None = None
    base_counts: float = 100.0
    amplitude_counts: float = 1800.0
    reference_integration_us: float = 90.0
    visibility: float = 0.8
    source_width_fraction: float = 0.3
    mean_opd_nm: float = 300_000.0
    modulation_amplitude_nm: float = 50_000.0
    modulation_frequency_hz: float = 0.4
    noise_counts: float = 5.0
    _coefficients: tuple[float, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Resolve the default calibration coefficients."""
        coefficients = self.coefficients_nm
        if coefficients is None:
            coefficients = _default_coefficients()
        object.__setattr__(self, "_coefficients", tuple(float(c) for c in coefficients))

    def wavelength_nm(self, n_pixels: int = N_PIXELS) -> np.ndarray:
        """Return the true wavelength of each simulated pixel.

        Args:
            n_pixels: Number of pixels.

        Returns:
            ``float64`` array of shape ``(n_pixels,)``, in nm.

        """
        return np.polynomial.polynomial.polyval(
            np.arange(n_pixels, dtype=np.float64), np.asarray(self._coefficients)
        )

    def opd_nm(self, t_s: float | np.ndarray) -> np.ndarray:
        """Return the true OPD at clock time ``t_s``.

        With a :class:`VirtualClock`, ``Frame.line_times_s`` are the exact
        times at which the simulator generated each line, so
        ``opd_nm(frame.line_times_s)`` is the reference OPD of every line.
        With the host clock they differ by the anchor error (A6).

        Args:
            t_s: Clock times, in seconds.

        Returns:
            ``OPD₀ − β · sin(2π f t)`` in nm, with the shape of ``t_s``.

        """
        phase = (
            2 * np.pi * self.modulation_frequency_hz * np.asarray(t_s, dtype=np.float64)
        )
        return self.mean_opd_nm - self.modulation_amplitude_nm * np.sin(phase)

    def counts(
        self,
        line_times_s: np.ndarray,
        *,
        integration_time_us: int = 90,
        bit_depth: int = 12,
        n_pixels: int = N_PIXELS,
        rng: np.random.Generator | None = None,
    ) -> np.ndarray:
        """Generate the lines that end at ``line_times_s``.

        Args:
            line_times_s: End of each line period, in clock seconds.
            integration_time_us: Integration time; scales the amplitude.
            bit_depth: ADC depth; the result is clipped to ``2^bit_depth − 1``.
            n_pixels: Pixels per line.
            rng: Noise generator; ``None`` or ``noise_counts == 0`` gives a
                noiseless, deterministic result.

        Returns:
            Counts, ``uint16`` of shape ``(len(line_times_s), n_pixels)``,
            C-contiguous.

        """
        wavenumber, envelope = _spectral_axis(
            self._coefficients, n_pixels, self.source_width_fraction
        )
        opd = self.opd_nm(np.asarray(line_times_s, dtype=np.float64))
        scale = (
            self.amplitude_counts * integration_time_us / self.reference_integration_us
        )
        signal = np.cos(np.multiply.outer(opd, wavenumber))
        signal *= self.visibility
        signal += 1.0
        signal *= scale * envelope
        signal += self.base_counts
        if rng is not None and self.noise_counts > 0:
            signal += rng.normal(0.0, self.noise_counts, signal.shape)
        np.rint(signal, out=signal)
        np.clip(signal, 0, 2**bit_depth - 1, out=signal)
        return np.ascontiguousarray(signal, dtype=np.uint16)


class FaultKind(enum.Enum):
    """Faults that :meth:`SimulatedDriver.inject` can emulate."""

    COMMAND_ERR = "command_err"
    """Serial commands answer ``<err>``: ``CommandRejectedError``."""
    SERIAL_TIMEOUT = "serial_timeout"
    """Serial commands get no answer: ``CommunicationError``."""
    STALL = "stall"
    """The grabber stops producing blocks until :meth:`SimulatedDriver.clear_faults`."""
    OVERWRITE = "overwrite"
    """The next ``read()`` finds its first ``n`` blocks already overwritten."""
    GRABBER_LOST = "grabber_lost"
    """The grabber's lost-frame counter grows by ``n``."""


@dataclass(frozen=True)
class Fault:
    """A fault to inject in a :class:`SimulatedDriver`.

    Attributes:
        kind: What fails.
        n: For command faults, how many commands fail; for ``OVERWRITE`` and
            ``GRABBER_LOST``, how many blocks.
        after: For command faults, how many commands succeed first.

    """

    kind: FaultKind
    n: int = 1
    after: int = 0

    @classmethod
    def command_err(cls, n: int = 1, *, after: int = 0) -> "Fault":
        """Reject ``n`` serial commands with ``<err>`` after ``after`` good ones.

        Args:
            n: Commands that fail.
            after: Commands that succeed before the first failure.

        Returns:
            The fault.

        """
        return cls(FaultKind.COMMAND_ERR, n, after)

    @classmethod
    def serial_timeout(cls, n: int = 1, *, after: int = 0) -> "Fault":
        """Leave ``n`` serial commands unanswered after ``after`` good ones.

        Args:
            n: Commands that fail.
            after: Commands that succeed before the first failure.

        Returns:
            The fault.

        """
        return cls(FaultKind.SERIAL_TIMEOUT, n, after)

    @classmethod
    def stall(cls) -> "Fault":
        """Stop producing blocks until the faults are cleared.

        Returns:
            The fault.

        """
        return cls(FaultKind.STALL)

    @classmethod
    def overwrite(cls, n: int) -> "Fault":
        """Make the next ``read()`` miss its first ``n`` blocks.

        Args:
            n: Blocks reported as overwritten.

        Returns:
            The fault.

        """
        return cls(FaultKind.OVERWRITE, n)

    @classmethod
    def grabber_lost(cls, n: int) -> "Fault":
        """Increase the grabber lost-frame counter by ``n``.

        Args:
            n: Frames reported as lost by the grabber.

        Returns:
            The fault.

        """
        return cls(FaultKind.GRABBER_LOST, n)


@dataclass
class _CommandFault:
    kind: FaultKind
    remaining: int
    skip: int


class SimulatedDriver:
    """``SpectrometerDriver`` that emulates the Cobra and the IMAQ ring (A9).

    Attributes:
        model: Physics of the simulated signal.
        lines_per_frame: Lines per block (``L``).
        max_buffer_frames: Largest ring the "driver" accepts; larger requests
            are trimmed, as pylablib does (``IMAQ.py:468``).
        copy_s_per_block: Clock time each block takes to copy in ``read()``,
            to emulate slow copies.
        max_poll_timeout_s: Largest ``timeout_s`` passed to :meth:`poll`, to
            check the lock discipline in tests.

    """

    def __init__(  # noqa: PLR0913
        self,
        model: SimulationModel | None = None,
        *,
        clock: Clock | None = None,
        seed: int | None = None,
        lines_per_frame: int = SIM_LINES_PER_FRAME,
        max_buffer_frames: int = DEFAULT_MAX_BUFFER_FRAMES,
        copy_s_per_block: float = 0.0,
    ) -> None:
        """Create a simulated device, closed.

        Args:
            model: Physics of the signal; ``SimulationModel()`` by default.
            clock: Time base; the host clock by default.
            seed: Seed of the noise generator.
            lines_per_frame: Lines per block (``L``).
            max_buffer_frames: Largest ring accepted by ``start_acquisition``.
            copy_s_per_block: Clock time each block takes to copy.

        """
        self.model = model if model is not None else SimulationModel()
        self._clock = clock if clock is not None else SYSTEM_CLOCK
        self._rng = np.random.default_rng(seed)
        self.lines_per_frame = lines_per_frame
        self.max_buffer_frames = max_buffer_frames
        self.copy_s_per_block = copy_s_per_block
        self.max_poll_timeout_s = 0.0
        self.commands: list[str] = []
        self._command_faults: list[_CommandFault] = []
        self._overwrite_pending = 0
        self._grabber_lost = 0
        self._stall_started_at: float | None = None
        # inject() and clear_faults() may run in a test thread while the
        # controller reads: the ring state is guarded by this lock.
        self._lock = threading.RLock()
        self._reset()

    def _reset(self) -> None:
        self._opened = False
        self._initialized = False
        self._registers = dict(_INIT_REGISTERS)
        self._acquiring = False
        self._t0 = 0.0
        self._block_s = 1.0
        self._n_slots = 0
        self._last_polled = 0

    @property
    def clock(self) -> Clock:
        """Clock of the simulated block production."""
        return self._clock

    @property
    def scanning(self) -> bool:
        """Whether the simulated sensor is scanning (``lsc 1``)."""
        return self._registers["lsc"] == 1

    @property
    def acquiring(self) -> bool:
        """Whether a simulated acquisition is running."""
        return self._acquiring

    @property
    def registers(self) -> dict[str, int]:
        """Copy of the emulated device registers."""
        return dict(self._registers)

    # -- faults ---------------------------------------------------------------

    def inject(self, fault: Fault) -> None:
        """Inject a fault.

        Args:
            fault: What to emulate.

        """
        logger.info("Falla inyectada en el simulador: %s", fault)
        with self._lock:
            if fault.kind in {FaultKind.COMMAND_ERR, FaultKind.SERIAL_TIMEOUT}:
                self._command_faults.append(
                    _CommandFault(fault.kind, fault.n, fault.after)
                )
            elif fault.kind is FaultKind.STALL:
                if self._stall_started_at is None:
                    self._stall_started_at = self._clock.now()
            elif fault.kind is FaultKind.OVERWRITE:
                self._overwrite_pending += fault.n
            elif fault.kind is FaultKind.GRABBER_LOST:
                self._grabber_lost += fault.n

    def clear_faults(self) -> None:
        """Remove pending faults; a stalled ring resumes from where it stopped."""
        with self._lock:
            self._command_faults.clear()
            self._overwrite_pending = 0
            if self._stall_started_at is not None:
                self._t0 += self._clock.now() - self._stall_started_at
                self._stall_started_at = None

    # -- serial commands --------------------------------------------------------

    def _check_fault(self, text: str) -> None:
        if not self._command_faults:
            return
        fault = self._command_faults[0]
        if fault.skip > 0:
            fault.skip -= 1
            return
        fault.remaining -= 1
        if fault.remaining <= 0:
            self._command_faults.pop(0)
        if fault.kind is FaultKind.COMMAND_ERR:
            msg = f"El espectrómetro respondió <err> a «{text}» (simulado)"
            raise CommandRejectedError(msg, command=text)
        msg = f"El espectrómetro no respondió a «{text}» (simulado)"
        raise CommunicationError(msg)

    def _command(self, name: str, value: int | None = None) -> None:
        text = name if value is None else f"{name} {value}"
        self.commands.append(text)
        if name != "init" and not self._initialized:
            msg = f"«{text}» antes de init (Manual Cobra §1.4)"
            raise AssertionError(msg)
        if name in {"gain", "offset", "int", "ltm", "ats"} and self.scanning:
            msg = f"«{text}» con el sensor escaneando (Manual Cobra §2.3)"
            raise AssertionError(msg)
        self._check_fault(text)
        if name == "init":
            self._initialized = True
            self._registers = dict(_INIT_REGISTERS)
            return
        self._registers[name] = value
        integration, line_time = self._registers["int"], self._registers["ltm"]
        if integration > line_time - MIN_DEAD_TIME_US:
            msg = (
                f"int {integration} > ltm {line_time} − 2 tras «{text}» "
                "(Manual Cobra §2.3)"
            )
            raise AssertionError(msg)

    # -- SpectrometerDriver -------------------------------------------------------

    def list_cameras(self) -> list[str]:
        """Return the simulated camera.

        Returns:
            ``["sim"]``.

        """
        return [SIM_CAMERA_ID]

    def open(self, camera_id: str) -> DeviceIdentity:
        """Open the simulated device: ``init``, ``lsc 0`` and ``ats 0``.

        Args:
            camera_id: Must be ``"sim"``.

        Returns:
            The fixed identity of the simulator.

        Raises:
            CommunicationError: If ``camera_id`` is not ``"sim"`` or an
                injected fault hits these commands.

        """
        if camera_id != SIM_CAMERA_ID:
            msg = f"La cámara {camera_id!r} no existe en el simulador"
            raise CommunicationError(msg)
        self._reset()
        self._opened = True
        self._command("init")
        self._command("lsc", 0)
        self._command("ats", 0)
        return DeviceIdentity(
            camera_id=SIM_CAMERA_ID,
            model=SIM_MODEL,
            n_pixels=N_PIXELS,
            lines_per_frame=self.lines_per_frame,
            bits_per_pixel=SIM_BITS_PER_PIXEL,
            bytes_per_pixel=SIM_BYTES_PER_PIXEL,
            grabber_serial=None,
        )

    def close(self) -> None:
        """Stop and reset the simulated device. Idempotent."""
        self._reset()

    def configure(
        self, current: SensorSettings | None, target: SensorSettings
    ) -> SensorSettings:
        """Apply the A3 command plan to the emulated registers.

        Args:
            current: Settings the device has now, or ``None`` if unknown.
            target: Settings to reach.

        Returns:
            ``target``.

        Raises:
            AssertionError: If the acquisition is running (manual rule).

        """
        if self._acquiring:
            msg = "configure() con la adquisición en marcha"
            raise AssertionError(msg)
        for name, value in configuration_commands(current, target):
            self._command(name, value)
        return target

    def start_acquisition(self, buffer_frames: int) -> int:
        """Start a new ring at the current clock time.

        Args:
            buffer_frames: Requested ring size in blocks.

        Returns:
            The real size, trimmed to ``max_buffer_frames``.

        """
        with self._lock:
            line_time_us = self._registers["ltm"]
            self._block_s = self.lines_per_frame * line_time_us / US_PER_S
            self._n_slots = max(1, min(buffer_frames, self.max_buffer_frames))
            self._t0 = self._clock.now()
            if self._stall_started_at is not None:
                self._stall_started_at = self._t0
            self._last_polled = 0
            self._acquiring = True
            return self._n_slots

    def stop_acquisition(self) -> None:
        """Stop the simulated acquisition. Idempotent."""
        self._acquiring = False

    def _acquired(self) -> int:
        with self._lock:
            if not self._acquiring or not self.scanning:
                return self._last_polled
            now = self._clock.now()
            if self._stall_started_at is not None:
                now = self._stall_started_at
            elapsed_blocks = (now - self._t0) / self._block_s
            return max(0, math.floor(elapsed_blocks + _BLOCK_EPSILON))

    def _wait_s(self, acquired: int, timeout_s: float) -> float:
        with self._lock:
            stalled = self._stall_started_at is not None
            if not self._acquiring or not self.scanning or stalled:
                return timeout_s
            next_block_s = self._t0 + (acquired + 1) * self._block_s
            return min(timeout_s, max(0.0, next_block_s - self._clock.now()))

    def poll(self, timeout_s: float) -> int:
        """Return ``m``; wait up to ``timeout_s`` if no new block arrived.

        Args:
            timeout_s: Longest wait, in clock seconds.

        Returns:
            Complete blocks since ``start_acquisition``.

        """
        self.max_poll_timeout_s = max(self.max_poll_timeout_s, timeout_s)
        acquired = self._acquired()
        if acquired <= self._last_polled and timeout_s > 0:
            self._clock.sleep(self._wait_s(acquired, timeout_s))
            acquired = self._acquired()
        self._last_polled = max(self._last_polled, acquired)
        return acquired

    def read(self, first: int, stop: int) -> RawBlock:
        """Generate blocks ``[first, stop)`` that are still in the ring.

        Args:
            first: First block wanted.
            stop: One past the last block wanted.

        Returns:
            The blocks found, from ``first_frame`` on.

        Raises:
            CommunicationError: If no acquisition is running.

        """
        with self._lock:
            if not self._acquiring:
                msg = "read() sin adquisición en marcha (simulado)"
                raise CommunicationError(msg)
            acquired = self._acquired()
            stop = min(stop, acquired)
            start = max(first, acquired - self._n_slots, 0)
            if self._overwrite_pending:
                start += self._overwrite_pending
                self._overwrite_pending = 0
            start = min(start, max(stop, first))
            n_blocks = max(0, stop - start)
            lines = self._generate(start, n_blocks)
        if n_blocks and self.copy_s_per_block > 0:
            self._clock.sleep(self.copy_s_per_block * n_blocks)
        return RawBlock(first_frame=start, lines=lines)

    def _generate(self, first_block: int, n_blocks: int) -> np.ndarray:
        n_lines = n_blocks * self.lines_per_frame
        if n_lines == 0:
            return np.empty((0, N_PIXELS), dtype=np.uint16)
        line_time_us = self._registers["ltm"]
        first_line = first_block * self.lines_per_frame
        indices = np.arange(first_line + 1, first_line + n_lines + 1, dtype=np.float64)
        times = self._t0 + indices * (line_time_us / US_PER_S)
        return self.model.counts(
            times,
            integration_time_us=self._registers["int"],
            bit_depth=_bit_depth(line_time_us),
            rng=self._rng,
        )

    def grabber_lost_frames(self) -> int:
        """Return the frames reported lost by ``GRABBER_LOST`` faults.

        Returns:
            Cumulative count.

        """
        return self._grabber_lost

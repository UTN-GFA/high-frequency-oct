"""Sensor settings of the Cobra 2048, their limits and the bit depth (A1, A2).

Every hardware constant cites its source. "Manual Cobra" is the Wasatch
Photonics Cobra 2048 manual.
"""

from dataclasses import dataclass

from hfoct.spectrometer.errors import InvalidSettingsError

US_PER_S = 1_000_000

# Spectral pixels of the internal line scan array: Manual Cobra §1.1 and
# Table 1 ("Cobra 2048").
N_PIXELS = 2048

# Inclusive (min, max) ranges, all in integer register units.
# Manual Cobra §2.3, p. 8: "Range is 0 to 255".
GAIN_RANGE: tuple[int, int] = (0, 255)
# Manual Cobra §2.3, p. 8: "Range is 0 to 255".
OFFSET_RANGE: tuple[int, int] = (0, 255)
# Manual Cobra §2.3, p. 9: integration time from 1 to 32 767 µs.
INTEGRATION_TIME_RANGE_US: tuple[int, int] = (1, 32_767)
# Measured in the lab: below 25 µs the camera answers with an error. The
# manual allows 22 µs (Manual Cobra §2.3, p. 9). Decided on 2026-11-27.
LINE_TIME_RANGE_US: tuple[int, int] = (25, 65_535)
# Manual Cobra §2.3, p. 9: the integration time must be "at least 2 µs less"
# than the line time, i.e. integration_time_us <= line_time_us - 2.
MIN_DEAD_TIME_US = 2
# Derived from the measured minimum line time: 1e6 / 25 = 40 000 lines/s.
# Table 1 of the manual specifies 45 000.
MAX_LINE_RATE_HZ: float = US_PER_S / LINE_TIME_RANGE_US[0]

# Manual Cobra, Table 1: maximum line rate (lines/s) for each bit depth,
# from the deepest to the shallowest.
BIT_DEPTH_MAX_RATE_HZ: tuple[tuple[int, int], ...] = (
    (12, 12_000),
    (11, 24_000),
    (10, 45_000),
)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class SensorSettings:
    """Sensor registers of the Cobra 2048, validated on creation (A1).

    An invalid instance cannot exist: out-of-range values raise
    :class:`InvalidSettingsError` listing every violation, and nothing is
    clipped or adjusted.

    Attributes:
        gain: Sensor gain register, 0 to 255.
        offset: Sensor offset register, 0 to 255.
        integration_time_us: Integration time (``int``), 1 to 32 767 µs, and at
            most ``line_time_us - 2``.
        line_time_us: Line time (``ltm``), 25 to 65 535 µs.

    """

    gain: int
    offset: int
    integration_time_us: int
    line_time_us: int

    def __post_init__(self) -> None:
        """Validate every rule of A1 and report all violations together.

        Raises:
            InvalidSettingsError: If any rule fails.

        """
        violations = []
        checks = (
            ("gain", self.gain, GAIN_RANGE, ""),
            ("offset", self.offset, OFFSET_RANGE, ""),
            (
                "integration_time_us",
                self.integration_time_us,
                INTEGRATION_TIME_RANGE_US,
                " µs",
            ),
            ("line_time_us", self.line_time_us, LINE_TIME_RANGE_US, " µs"),
        )
        for name, value, (low, high), unit in checks:
            if not _is_int(value):
                violations.append(f"{name} debe ser un entero (se recibió {value!r})")
            elif not low <= value <= high:
                violations.append(
                    f"{name} debe estar entre {low} y {high}{unit} (se recibió {value})"
                )
        if (
            _is_int(self.integration_time_us)
            and _is_int(self.line_time_us)
            and self.integration_time_us > self.line_time_us - MIN_DEAD_TIME_US
        ):
            violations.append(
                f"integration_time_us ({self.integration_time_us} µs) debe ser al "
                f"menos {MIN_DEAD_TIME_US} µs menor que line_time_us "
                f"({self.line_time_us} µs)"
            )
        if violations:
            raise InvalidSettingsError(violations)

    @property
    def line_rate_hz(self) -> float:
        """Line rate in lines per second: ``1e6 / line_time_us``."""
        return US_PER_S / self.line_time_us

    @property
    def bit_depth(self) -> int:
        """ADC bit depth at this line rate: 12, 11 or 10 (A2, Table 1)."""
        for depth, max_rate_hz in BIT_DEPTH_MAX_RATE_HZ:
            # rate <= max  <=>  1e6 <= max * ltm, exact in integers.
            if US_PER_S <= max_rate_hz * self.line_time_us:
                return depth
        # Unreachable: LINE_TIME_RANGE_US keeps the rate below the last limit.
        return BIT_DEPTH_MAX_RATE_HZ[-1][0]

    def block_period_s(self, lines_per_frame: int) -> float:
        """Return the duration of one grabber block.

        Args:
            lines_per_frame: Lines per block (``L``), at least 1.

        Returns:
            ``L · line_time_us · 1e-6``, in seconds.

        Raises:
            ValueError: If ``lines_per_frame`` is less than 1.

        """
        if lines_per_frame < 1:
            msg = f"lines_per_frame must be >= 1, got {lines_per_frame}"
            raise ValueError(msg)
        return lines_per_frame * self.line_time_us / US_PER_S

    def read_duration_s(self, n_lines: int, lines_per_frame: int) -> float:
        """Return how long reading ``n_lines`` takes, rounded up to whole blocks.

        Args:
            n_lines: Lines to read, at least 0.
            lines_per_frame: Lines per block (``L``), at least 1.

        Returns:
            ``ceil(n_lines / L) · L · line_time_us · 1e-6``, in seconds.

        Raises:
            ValueError: If ``n_lines`` is negative or ``lines_per_frame`` is
                less than 1.

        """
        if n_lines < 0:
            msg = f"n_lines must be >= 0, got {n_lines}"
            raise ValueError(msg)
        period_s = self.block_period_s(lines_per_frame)
        blocks = -(-n_lines // lines_per_frame)  # exact integer ceil
        return blocks * period_s


# Example sequence of the manual: Manual Cobra §1.4, p. 6.
DEFAULT_SETTINGS = SensorSettings(
    gain=187, offset=255, integration_time_us=90, line_time_us=100
)

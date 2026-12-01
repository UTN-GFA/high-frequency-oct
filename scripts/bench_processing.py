"""Benchmark of the processing budget (A8 of docs/wiki/procesamiento.md).

Builds a ``Processor`` with the λ axis of the current calibration for
``length_opd`` ∈ {2048, 8192, 18 000}, times ``process(frame)`` on synthetic
frames of 100 x 2048 ``uint16`` and checks the CZT against
``scipy.signal.ZoomFFT`` in float64.

Usage::

    uv run python scripts/bench_processing.py            # report
    uv run python scripts/bench_processing.py --check    # exit 1 if B1 or B3 fail

The frames are generated here, like the simulator does: a Gaussian source on a
pedestal with fringes whose OPD oscillates between lines, plus noise.
"""

import argparse
import os
import platform
import statistics
import sys
import time
from dataclasses import dataclass

import numpy as np
import scipy
from scipy.signal import ZoomFFT

from hfoct.processing import (
    PROCESSING_VERSION,
    BackgroundReference,
    ProcessingConfig,
    Processor,
)
from hfoct.spectrometer import DEFAULT_SETTINGS, Frame

N_PIXELS = 2048
# Current calibration of the Cobra SRC (src/WasatchAPI.py): 794.22–877.97 nm.
CALIBRATION_NM = (7.94223e2, 4.62979e-2, -2.60004e-6, -1.48385e-11)

# Budget (A8). B1: live view, 100 lines with length_opd = 2048.
B1_LENGTH_OPD = 2048
B1_MEDIAN_MS = 25.0
B1_P95_MS = 50.0
# B3: building a Processor in the GUI thread.
B3_BUILD_MS = 5.0
CZT_MAX_ERROR = 1e-5
BUILD_REPEATS = 20
P95 = 95


@dataclass(frozen=True)
class Result:
    """Timings of one ``length_opd``."""

    label: str
    length_opd: int
    build_median_ms: float
    build_max_ms: float
    median_ms: float
    p95_ms: float
    lines_per_s: float
    czt_error: float


def wavelength_nm() -> np.ndarray:
    """λ of each pixel with the current calibration."""
    return np.polynomial.polynomial.polyval(np.arange(N_PIXELS), CALIBRATION_NM)


def synthetic_frames(
    wavelength: np.ndarray, n_lines: int, n_frames: int, seed: int = 0
) -> list[Frame]:
    """Frames of a mirror oscillating in OPD, like the simulator."""
    rng = np.random.default_rng(seed)
    k = 2 * np.pi / wavelength
    envelope = np.exp(-(((k - k.mean()) / (0.3 * np.ptp(k))) ** 2))
    frames = []
    for sequence in range(n_frames):
        t = (sequence * n_lines + np.arange(n_lines)) * 1e-4
        opd = 2.0e6 + 0.5e6 * np.sin(2 * np.pi * 7.0 * t)
        counts = 600 + envelope * (250 + 80 * np.cos(np.outer(opd, k)))
        counts += rng.normal(0, 3, counts.shape)
        lines = np.ascontiguousarray(np.rint(counts).astype(np.uint16))
        frames.append(
            Frame(
                lines=lines,
                line_times_s=t,
                settings=DEFAULT_SETTINGS,
                lost_lines=0,
                sequence=sequence,
            )
        )
    return frames


def czt_error(processor: Processor, lines: np.ndarray) -> float:
    """Max of |CZT − ZoomFFT| relative to the maximum of each line."""
    resolved = processor.resolved
    axis = processor.axis
    reference = ZoomFFT(
        axis.n_k,
        [resolved.min_opd_nm / (2 * np.pi), resolved.max_opd_nm / (2 * np.pi)],
        resolved.length_opd,
        fs=1 / axis.dk_rad_per_nm,
        endpoint=False,
    )
    expected = np.abs(reference(processor.resample(lines), axis=-1)) / axis.n_k
    error = np.abs(processor.spectra(lines) - expected)
    return float((error / expected.max(axis=-1, keepdims=True)).max())


def bench(  # noqa: PLR0913
    label: str,
    config: ProcessingConfig,
    wavelength: np.ndarray,
    background: BackgroundReference,
    frames: list[Frame],
    warmup: int,
    repeats: int,
) -> Result:
    """Time the construction and ``process()`` of one configuration."""
    Processor(wavelength, config, background)  # first build: imports, caches
    builds = []
    for _ in range(BUILD_REPEATS):
        start = time.perf_counter()
        processor = Processor(wavelength, config, background)
        builds.append((time.perf_counter() - start) * 1e3)

    for i in range(warmup):
        processor.process(frames[i % len(frames)])
    times = []
    for i in range(repeats):
        frame = frames[i % len(frames)]
        start = time.perf_counter()
        processor.process(frame)
        times.append((time.perf_counter() - start) * 1e3)
    median = statistics.median(times)
    n_lines = frames[0].n_lines
    return Result(
        label=label,
        length_opd=processor.length_opd,
        build_median_ms=statistics.median(builds),
        build_max_ms=max(builds),
        median_ms=median,
        p95_ms=float(np.percentile(times, P95)),
        lines_per_s=n_lines / (median * 1e-3),
        czt_error=czt_error(processor, frames[0].lines),
    )


def cpu_name() -> str:
    """Readable CPU name; on Windows from the registry."""
    if sys.platform == "win32":
        try:
            import winreg  # noqa: PLC0415

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            )
            with key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Command line options."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if B1 or B3 fail")
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--repeats", type=int, default=200)
    parser.add_argument("--lines", type=int, default=100, help="lines per frame")
    parser.add_argument(
        "--background",
        choices=("none", "reference", "frame_mean"),
        default="reference",
        help="background_mode of every configuration",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the benchmark and print the report.

    Returns:
        0, or 1 with ``--check`` when B1 or B3 fail.

    """
    args = parse_args(argv)
    wavelength = wavelength_nm()
    frames = synthetic_frames(wavelength, args.lines, n_frames=10)
    background = BackgroundReference.from_lines(
        np.full((1, N_PIXELS), 600.0), settings=DEFAULT_SETTINGS, camera_id="bench"
    )
    mode = args.background
    configs = [
        ("default band", ProcessingConfig(length_opd=2048, background_mode=mode)),
        ("default band", ProcessingConfig(length_opd=8192, background_mode=mode)),
        (
            "1.2-3.0 mm, 100 nm",
            ProcessingConfig.with_opd_step(100.0, 1.2e6, 3.0e6, background_mode=mode),
        ),
    ]

    print(f"CPU: {cpu_name()} ({os.cpu_count()} threads)")
    print(f"OS: {platform.platform()}")
    print(
        f"Python {platform.python_version()}, numpy {np.__version__}, "
        f"scipy {scipy.__version__}, PROCESSING_VERSION {PROCESSING_VERSION}"
    )
    print(
        f"Frame: {args.lines} x {N_PIXELS} uint16, background_mode={mode!r}, "
        f"{args.warmup} warm-up + {args.repeats} timed calls of process()"
    )
    print()
    header = (
        f"{'length_opd':>10}  {'band':<20}{'build ms':>10}{'(max)':>8}"
        f"{'median ms':>11}{'p95 ms':>9}{'lines/s':>9}{'CZT error':>11}"
    )
    print(header)
    print("-" * len(header))
    results = []
    for label, config in configs:
        result = bench(
            label, config, wavelength, background, frames, args.warmup, args.repeats
        )
        results.append(result)
        print(
            f"{result.length_opd:>10}  {result.label:<20}"
            f"{result.build_median_ms:>10.2f}{result.build_max_ms:>8.2f}"
            f"{result.median_ms:>11.2f}{result.p95_ms:>9.2f}"
            f"{result.lines_per_s:>9.0f}{result.czt_error:>11.1e}"
        )

    b1 = next(r for r in results if r.length_opd == B1_LENGTH_OPD)
    b1_ok = b1.median_ms <= B1_MEDIAN_MS and b1.p95_ms <= B1_P95_MS
    b3_ok = all(r.build_median_ms <= B3_BUILD_MS for r in results)
    czt_ok = all(r.czt_error <= CZT_MAX_ERROR for r in results)
    print()
    print(
        f"B1 (median <= {B1_MEDIAN_MS:g} ms, p95 <= {B1_P95_MS:g} ms with "
        f"length_opd = {B1_LENGTH_OPD}): {'OK' if b1_ok else 'FAIL'}"
    )
    print(f"B3 (build <= {B3_BUILD_MS:g} ms, median): {'OK' if b3_ok else 'FAIL'}")
    print(f"CZT error <= {CZT_MAX_ERROR:g}: {'OK' if czt_ok else 'FAIL'}")
    if args.check and not (b1_ok and b3_ok):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

r"""Script of lab visit 1: tests with the real Cobra 2048 (H2, H4, H5 and H6).

They are deselected by default. With the camera powered for at least 30 s
(Manual Cobra, Table 6), run::

    uv run pytest -m hardware tests/spectrometer/test_hardware.py \
        -o log_cli=true --log-cli-level=INFO

Environment variables:

- ``HFOCT_CAMERA``: IMAQ interface (default: the first of ``list_cameras()``).
- ``HFOCT_CALIBRATION``: calibration JSON (default: the packaged one).

Every measurement is logged as ``MEDIDO <tema>: …`` to copy it to
``docs/wiki/temas_abiertos.md``. The tests restore ``DEFAULT_SETTINGS`` after
each one. H3 (real line period) runs last and is optional: skip it with
``-k "not line_period"`` if time is short.
"""

import logging
import os
import time
from collections.abc import Iterator

import numpy as np
import pytest

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    CobraDriver,
    CommunicationError,
    Frame,
    SensorSettings,
    SpectrometerController,
    SpectrometerReservation,
    StreamProfile,
)

pytestmark = pytest.mark.hardware

logger = logging.getLogger("hfoct.hardware")

# Expected geometry of the camera file (H4).
EXPECTED_LINES_PER_FRAME = 100
EXPECTED_BYTES_PER_PIXEL = 2
# H5: largest relative difference between the mean of the first block and the
# mean of the next ones before the first block is considered anomalous.
FIRST_BLOCK_TOLERANCE = 0.10
# H2: line times whose border int = ltm − 2 is tried (25 µs is the measured
# minimum; 41/42 and 83/84 are the bit depth changes of A2).
BORDER_LINE_TIMES_US = (25, 26, 41, 42, 83, 84, 100, 1000, 10_000)
LONGEST_LINE_TIME_US = 65_535
# H3: line times of the period measurement and the duration of each read.
PERIOD_LINE_TIMES_US = (25, 100, 1000)
PERIOD_READ_S = 3.0


def measured(topic: str, message: str, *args: object) -> None:
    """Log a measurement with the prefix used to copy it to the wiki."""
    logger.info("MEDIDO %s: " + message, topic, *args)


def block_stats(frame: Frame, lines_per_frame: int) -> np.ndarray:
    """Return (mean, std, min, max) of each block of the frame."""
    blocks = frame.lines.reshape(-1, lines_per_frame, frame.n_pixels).astype(np.float64)
    return np.stack(
        [
            blocks.mean(axis=(1, 2)),
            blocks.std(axis=(1, 2)),
            blocks.min(axis=(1, 2)),
            blocks.max(axis=(1, 2)),
        ],
        axis=1,
    )


@pytest.fixture(scope="module")
def cobra() -> CobraDriver:
    """The real driver (pylablib is imported here, on first use)."""
    return CobraDriver()


@pytest.fixture(scope="module")
def controller(cobra: CobraDriver) -> Iterator[SpectrometerController]:
    """A controller connected to the real Cobra with DEFAULT_SETTINGS."""
    controller = SpectrometerController(cobra)
    cameras = controller.list_cameras()
    measured("H4", "cámaras IMAQ: %s", cameras)
    camera_id = os.environ.get("HFOCT_CAMERA") or cameras[0]
    calibration = os.environ.get("HFOCT_CALIBRATION")
    started = time.perf_counter()
    controller.connect(camera_id, DEFAULT_SETTINGS, calibration)
    measured("H15", "connect() tardó %.3f s", time.perf_counter() - started)
    yield controller
    controller.shutdown()


@pytest.fixture
def exclusive(controller: SpectrometerController) -> Iterator[SpectrometerReservation]:
    """An exclusive reservation that restores DEFAULT_SETTINGS at the end."""
    with controller.reserve("hardware_test", lock_settings=True) as reservation:
        try:
            yield reservation
        finally:
            reservation.apply_settings(DEFAULT_SETTINGS)


def test_identity_and_camera_file(
    controller: SpectrometerController, cobra: CobraDriver
) -> None:
    """H4: geometry of the camera file, grabber attributes and board."""
    info = controller.info
    assert info is not None
    measured(
        "H4",
        "modelo %r, L = %d, P = %d, %d bit/px, serie de la placa %s",
        info.model,
        info.lines_per_frame,
        info.n_pixels,
        info.bits_per_pixel,
        info.grabber_serial,
    )
    grabber = cobra.grabber
    assert grabber is not None
    dump = getattr(grabber, "get_all_grabber_attribute_values", None)
    if dump is not None:
        for name, value in sorted(dump().items()):
            measured("H4", "atributo %s = %r", name, value)
    measured(
        "H4",
        "revisar a mano en NI MAX los taps del archivo de cámara y en el "
        "Administrador de dispositivos el ancho del enlace PCIe (x4 esperado)",
    )
    assert info.n_pixels == 2048
    assert info.lines_per_frame == EXPECTED_LINES_PER_FRAME


def test_commands_answer_ok(exclusive: SpectrometerReservation) -> None:
    """A3: every command answers <ok>; logs how long apply_settings() takes (H15)."""
    sequence = [
        SensorSettings(194, 255, 90, 100),
        SensorSettings(194, 255, 40, 50),
        SensorSettings(194, 255, 900, 1000),
        SensorSettings(187, 200, 90, 100),
    ]
    for settings in sequence:
        started = time.perf_counter()
        applied = exclusive.apply_settings(settings)
        measured(
            "H15",
            "apply_settings(%s) tardó %.1f ms",
            settings,
            1e3 * (time.perf_counter() - started),
        )
        assert applied == settings


@pytest.mark.parametrize("line_time_us", BORDER_LINE_TIMES_US)
def test_integration_border(
    exclusive: SpectrometerReservation, line_time_us: int
) -> None:
    """H2: int = ltm − 2 is accepted and the camera keeps delivering lines."""
    settings = SensorSettings(187, 255, line_time_us - 2, line_time_us)
    try:
        exclusive.apply_settings(settings)
    except CommunicationError as error:
        measured(
            "H2",
            "ltm %d µs, int %d µs: RECHAZADO (%s)",
            line_time_us,
            line_time_us - 2,
            error,
        )
        raise
    frame = exclusive.read_lines(EXPECTED_LINES_PER_FRAME)
    measured(
        "H2",
        "ltm %d µs, int %d µs: aceptado; media %.1f cuentas, máximo %d, bit_depth %d",
        line_time_us,
        line_time_us - 2,
        frame.lines.mean(),
        frame.lines.max(),
        settings.bit_depth,
    )


def test_data_rate_at_the_minimum_line_time(
    exclusive: SpectrometerReservation, controller: SpectrometerController
) -> None:
    """H4: at ltm = 25 µs (164 MB/s) the board keeps up without losses."""
    exclusive.apply_settings(SensorSettings(187, 255, 23, 25))
    n_lines = 80_000  # 2 s
    started = time.perf_counter()
    frame = exclusive.read_lines(n_lines, allow_loss=True)
    elapsed = time.perf_counter() - started
    rate = frame.lines.nbytes / elapsed / 1e6
    measured(
        "H4",
        "ltm 25 µs: %d líneas en %.3f s (%.0f MB/s a la salida), %d perdidas",
        n_lines,
        elapsed,
        rate,
        frame.lost_lines,
    )
    assert frame.lost_lines == 0, "pérdidas a 40 000 líneas/s: revisar PCIe x4 y RAM"


def test_first_block_after_start(exclusive: SpectrometerReservation) -> None:
    """H5: the first block after starting the stream, and after lsc 1, is valid."""
    line = EXPECTED_LINES_PER_FRAME
    cases = {}
    cases["inicio del stream"] = exclusive.read_lines(4 * line)
    exclusive.apply_settings(SensorSettings(187, 255, 80, 100))  # lsc 0 … lsc 1
    cases["tras lsc 1"] = exclusive.read_lines(4 * line)
    for label, frame in cases.items():
        stats = block_stats(frame, line)
        for index, (mean, std, low, high) in enumerate(stats):
            measured(
                "H5",
                "%s, bloque %d: media %.1f, std %.1f, mín %d, máx %d",
                label,
                index,
                mean,
                std,
                low,
                high,
            )
        reference = stats[1:, 0].mean()
        deviation = abs(stats[0, 0] - reference) / max(reference, 1.0)
        measured(
            "H5",
            "%s: el bloque 0 se aparta %.1f %% de los siguientes",
            label,
            100 * deviation,
        )
        assert stats[0, 3] > 0, f"{label}: el primer bloque es todo ceros"
        assert deviation < FIRST_BLOCK_TOLERANCE, (
            f"{label}: el primer bloque es anómalo; usar discard_first_frames = 1"
        )


def test_framewait_with_the_longest_line_time(
    exclusive: SpectrometerReservation, cobra: CobraDriver
) -> None:
    """H6: with ltm = 65 535 µs a block takes 6.55 s; FRAMEWAIT_MSEC must allow it."""
    grabber = cobra.grabber
    assert grabber is not None
    framewait = grabber.get_grabber_attribute_value("FRAMEWAIT_MSEC", 0)
    settings = SensorSettings(187, 255, 90, LONGEST_LINE_TIME_US)
    block_s = settings.block_period_s(EXPECTED_LINES_PER_FRAME)
    measured("H6", "FRAMEWAIT_MSEC = %s ms; un bloque dura %.2f s", framewait, block_s)
    exclusive.apply_settings(settings)
    started = time.perf_counter()
    try:
        frame = exclusive.read_lines(2 * EXPECTED_LINES_PER_FRAME)
    except CommunicationError as error:
        measured("H6", "ERROR de IMAQ con bloques de %.2f s: %s", block_s, error)
        pytest.fail(
            f"H6: subir FRAMEWAIT_MSEC en NI MAX por encima de {3 * block_s:.1f} s"
        )
    elapsed = time.perf_counter() - started
    measured("H6", "2 bloques en %.2f s (se esperaban %.2f s)", elapsed, 2 * block_s)
    with exclusive.open_stream(StreamProfile.LIVE) as stream:
        started = time.perf_counter()
        stream.read_latest()
        measured(
            "H6",
            "read_latest() con ltm 65 535 µs tardó %.2f s",
            time.perf_counter() - started,
        )
    assert frame.n_lines == 2 * EXPECTED_LINES_PER_FRAME


@pytest.mark.parametrize("line_time_us", PERIOD_LINE_TIMES_US)
def test_line_period(exclusive: SpectrometerReservation, line_time_us: int) -> None:
    """H3 (optional): real line period against ltm, from the progress times."""
    exclusive.apply_settings(
        SensorSettings(187, 255, min(90, line_time_us - 2), line_time_us)
    )
    n_lines = int(PERIOD_READ_S / (line_time_us * 1e-6))
    observations: list[tuple[float, int]] = []
    frame = exclusive.read_lines(
        n_lines,
        progress=lambda lines: observations.append((time.perf_counter(), lines)),
    )
    times, lines = np.array(observations).T
    slope, _ = np.polyfit(lines, times, 1)
    measured(
        "H3",
        "ltm %d µs: período por progress %.3f µs (×%.4f); line_times_s abarca %.3f s",
        line_time_us,
        slope * 1e6,
        slope / (line_time_us * 1e-6),
        frame.line_times_s[-1] - frame.line_times_s[0],
    )

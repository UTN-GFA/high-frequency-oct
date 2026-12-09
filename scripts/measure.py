"""Measure a sweep from a preset JSON, without the GUI (adquisicion.md).

Connects to the spectrometer (or the simulator), shows the plan with its
warnings and estimates, asks for confirmation and leaves the measurement in
``<data-root>/<fecha_hora>_<nombre>/``, readable with ``load_measurement()``.

Usage::

    uv run python scripts/measure.py scripts/presets/barrido-rapido.json --sim --yes
    uv run python scripts/measure.py barrido-espejo --data-root D:/hfoct-datos

A bare preset name is looked up in ``scripts/presets/``. With ``--sim`` the
background prompts "cover the arm" by turning the fringes of the simulator
off. Ctrl+C cancels: the manifest is closed and the saved takes stay.

Exit status: 0 if the measurement completed, 1 if it ended otherwise, 2 if it
could not start (plan errors, no device, invalid preset).
"""

import argparse
import dataclasses
import json
import logging
import sys
from pathlib import Path

from hfoct.acquisition import (
    ConsoleListener,
    MeasurementError,
    MeasurementPlan,
    MeasurementRunner,
    MeasurementSummary,
    PlanContext,
    RunStatus,
    load_preset,
    plan_measurement,
)
from hfoct.acquisition.preferences import default_data_root
from hfoct.processing import ProcessingConfig, ProcessingError, Processor
from hfoct.spectrometer import (
    CobraDriver,
    SimulatedDriver,
    SpectrometerController,
    SpectrometerError,
)

PRESETS_DIR = Path(__file__).resolve().parent / "presets"
MB = 1e6
EXIT_OK, EXIT_NOT_COMPLETED, EXIT_SETUP = 0, 1, 2


class SimArmListener(ConsoleListener):
    """Console listener that covers the simulated arm: fringes off while asked."""

    def __init__(self, driver: SimulatedDriver, *, auto_confirm: bool) -> None:
        """Create the listener for the simulated ``driver``."""
        super().__init__(auto_confirm=auto_confirm)
        self._driver = driver
        self._model = driver.model

    def ask(self, message: str) -> bool:
        """Turn the fringes off before covering, on again after uncovering.

        Returns:
            The answer of the console.

        """
        if message.startswith("Tapa"):
            self._driver.model = dataclasses.replace(self._model, visibility=0.0)
        else:
            self._driver.model = self._model
        return super().ask(message)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line.

    Returns:
        The arguments.

    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("preset", nargs="?", help="preset JSON, or a name")
    parser.add_argument("--preset", dest="preset_option", help="same as PRESET")
    parser.add_argument("--sim", action="store_true", help="use the simulator")
    parser.add_argument("--camera", default="img0", help="IMAQ camera id")
    parser.add_argument("--calibration", type=Path, help="calibration JSON")
    parser.add_argument(
        "--processing",
        type=Path,
        help="ProcessingConfig JSON (band, bins, background mode)",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=default_data_root(),
        help="folder of the measurements (default: ~/hfoct-datos)",
    )
    parser.add_argument("--yes", action="store_true", help="do not ask anything")
    args = parser.parse_args(argv)
    args.preset = args.preset_option or args.preset
    if not args.preset:
        parser.error("falta el preset")
    return args


def print_plan(plan: MeasurementPlan) -> None:
    """Print the takes, the issues and the estimates."""
    print(f"{len(plan.takes)} tomas · {len(plan.distinct_settings)} combinaciones")
    print(" #   f (Hz)   ltm pedido → aplicado  int  bit  líneas  rep  fondo")
    for take in plan.takes:
        point = take.point
        settings = point.settings
        frequency = f"{point.frequency_hz:8g}" if point.frequency_hz else "       -"
        integration = settings.integration_time_us if settings else "?"
        bit = settings.bit_depth if settings else "?"
        key = "-" if point.background_key is None else f"b{point.background_key:02d}"
        print(
            f"{take.index:3d} {frequency} {point.line_time_us_requested:10.3f} → "
            f"{point.line_time_us:6d} µs {integration:>5} {bit:>4} "
            f"{point.n_lines:7d} {take.repetition:4d}  {key}"
        )
    estimate = plan.estimate
    print(
        f"Duración ≈ {estimate.duration_s:.1f} s (lectura {estimate.read_s:.1f} s, "
        f"fondos {estimate.background_s:.1f} s, procesamiento "
        f"{estimate.processing_s:.1f} s) · tamaño ≈ "
        f"{estimate.bytes_total / MB:.1f} MB"
    )
    for issue in plan.issues:
        mark = "ERROR" if issue.is_error else "aviso"
        print(f"  ({mark}) {issue}")


def print_summary(summary: MeasurementSummary) -> None:
    """Print the result against the estimate."""
    estimate = summary.estimate
    print(f"Estado: {summary.status.value}")
    if summary.error:
        print(f"Error: {summary.error}")
    print(
        f"Tomas: {summary.n_ok} guardadas, {summary.n_skipped} salteadas, "
        f"{summary.lost_lines_total} líneas perdidas, "
        f"{summary.rate_warnings} con ritmo fuera de tolerancia"
    )
    if estimate is not None:
        print(
            f"Duración: {summary.duration_s:.1f} s "
            f"(estimado {estimate.duration_s:.1f} s)"
        )
        print(
            f"Tamaño: {summary.bytes_written / MB:.2f} MB "
            f"(estimado {estimate.bytes_total / MB:.2f} MB)"
        )
    for warning in summary.warnings:
        print(f"  aviso: {warning}")
    if summary.folder is not None:
        print(f"Carpeta: {summary.folder}")
        print(f'Notebook: load_measurement(r"{summary.folder}")')


def load_processing(path: Path | None) -> ProcessingConfig:
    """Read a ProcessingConfig JSON, or return the default.

    Returns:
        The processing configuration.

    """
    if path is None:
        return ProcessingConfig()
    return ProcessingConfig.from_dict(json.loads(path.read_text(encoding="utf-8")))


def tolerate_console_encoding() -> None:
    """Replace the characters the console cannot encode instead of failing.

    A Windows console or a redirected output may use a legacy code page
    (cp1252) that cannot encode symbols such as "→". Without this, printing
    the plan aborts the measurement with ``UnicodeEncodeError``.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0911
    """Run the script.

    Returns:
        The exit status.

    """
    args = parse_args(argv)
    tolerate_console_encoding()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s"
    )
    try:
        config = load_preset(args.preset, directory=PRESETS_DIR)
        processing = load_processing(args.processing)
    except (MeasurementError, ProcessingError, OSError, ValueError) as error:
        print(f"Preset o procesamiento inválido: {error}", file=sys.stderr)
        return EXIT_SETUP
    driver = SimulatedDriver() if args.sim else CobraDriver()
    camera = "sim" if args.sim else args.camera
    with SpectrometerController(driver) as controller:
        try:
            info = controller.connect(camera, calibration=args.calibration)
            processor = Processor(info.wavelength_nm, processing)
        except (SpectrometerError, ProcessingError) as error:
            print(f"No se pudo preparar el equipo: {error}", file=sys.stderr)
            return EXIT_SETUP
        plan = plan_measurement(
            config,
            PlanContext(
                info=info,
                current_settings=controller.settings,
                max_read_lines=controller.max_read_lines,
                processor=processor,
                data_root=args.data_root,
            ),
        )
        print_plan(plan)
        if not plan.ok:
            return EXIT_SETUP
        confirm_no_raw = not config.save.raw
        if not args.yes:
            question = "¿Iniciar la medición"
            if confirm_no_raw:
                question += " SIN señal cruda (no se podrá reprocesar)"
            if input(f"{question}? [s/N] ").strip().lower() not in {"s", "si", "sí"}:
                print("Medición cancelada")
                return EXIT_NOT_COMPLETED
        listener = (
            SimArmListener(driver, auto_confirm=args.yes)
            if isinstance(driver, SimulatedDriver)
            else ConsoleListener(auto_confirm=args.yes)
        )
        runner = MeasurementRunner(controller, args.data_root, listener=listener)
        try:
            summary = runner.run(
                config, processor=processor, confirm_no_raw=confirm_no_raw
            )
        except MeasurementError as error:
            print(f"No se pudo iniciar la medición: {error}", file=sys.stderr)
            return EXIT_SETUP
        except KeyboardInterrupt:
            print("Medición interrumpida: el manifiesto quedó cerrado")
            return EXIT_NOT_COMPLETED
    print_summary(summary)
    return EXIT_OK if summary.status is RunStatus.COMPLETED else EXIT_NOT_COMPLETED


if __name__ == "__main__":
    sys.exit(main())

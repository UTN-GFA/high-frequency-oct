"""Configuration of the live view: rate, plots and their layout.

``LiveViewConfig`` is the section the live view adds to the preferences. It
holds neither the ``ProcessingConfig`` (the Application stores it apart) nor
the reference background, which is never persisted.
"""

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Self

from hfoct.live_view.errors import LiveViewConfigError
from hfoct.live_view.plot_options import (
    PLOT_OPTIONS,
    PeakTraceOptions,
    PlotOptions,
    RawOptions,
    TransformOptions,
    options_for,
)

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
"""Version written by :meth:`LiveViewConfig.to_dict`."""
MIN_REFRESH_RATE_HZ = 0.1
MAX_REFRESH_RATE_HZ = 60.0
MIN_CAPTURE_BLOCKS = 1
MAX_CAPTURE_BLOCKS = 100
MAX_ROWS = 4
"""Rows of the layout grid."""
MAX_COLS = 3
"""Columns of the layout grid."""


def check_refresh_rate(rate_hz: object) -> float:
    """Validate a target rate.

    Args:
        rate_hz: Requested rate, in Hz.

    Returns:
        The rate as ``float``.

    Raises:
        LiveViewConfigError: If it is not a number from 0.1 to 60 Hz.

    """
    if isinstance(rate_hz, bool) or not isinstance(rate_hz, int | float):
        msg = f"La tasa debe ser un número (se recibió {rate_hz!r})"
        raise LiveViewConfigError(msg, field="refresh_rate_hz")
    rate = float(rate_hz)
    if not (math.isfinite(rate) and MIN_REFRESH_RATE_HZ <= rate <= MAX_REFRESH_RATE_HZ):
        msg = (
            f"La tasa debe estar entre {MIN_REFRESH_RATE_HZ:g} y "
            f"{MAX_REFRESH_RATE_HZ:g} Hz (se recibió {rate_hz!r})"
        )
        raise LiveViewConfigError(msg, field="refresh_rate_hz")
    return rate


def check_capture_blocks(n_blocks: object) -> int:
    """Validate the blocks averaged by a background capture.

    Args:
        n_blocks: Requested blocks.

    Returns:
        The blocks as ``int``.

    Raises:
        LiveViewConfigError: If it is not an integer from 1 to 100.

    """
    if isinstance(n_blocks, bool) or not isinstance(n_blocks, int):
        msg = f"Los bloques deben ser un entero (se recibió {n_blocks!r})"
        raise LiveViewConfigError(msg, field="capture_blocks")
    if not MIN_CAPTURE_BLOCKS <= n_blocks <= MAX_CAPTURE_BLOCKS:
        msg = (
            f"Los bloques deben estar entre {MIN_CAPTURE_BLOCKS} y "
            f"{MAX_CAPTURE_BLOCKS} (se recibió {n_blocks})"
        )
        raise LiveViewConfigError(msg, field="capture_blocks")
    return n_blocks


def _check_int(name: str, value: object, low: int, high: int) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not low <= value <= high
    ):
        msg = f"{name} debe ser un entero entre {low} y {high} (se recibió {value!r})"
        raise LiveViewConfigError(msg, field=name)


@dataclass(frozen=True)
class PlotSlot:
    """One plot of the layout: its kind, position and options.

    In the first deliverable the layout is one column: ``col = 0`` and
    ``row`` is the order.

    Attributes:
        slot_id: Unique identifier, for example ``"transform-1"``.
        kind: Registered plot kind (``"raw"``, ``"transform"``,
            ``"peak_trace"``).
        visible: Whether it is shown.
        row: Row in the grid, from 0.
        col: Column in the grid, from 0.
        row_span: Rows it takes, at least 1.
        col_span: Columns it takes, at least 1.
        options: Options of its kind; ``None`` gives the defaults.

    """

    slot_id: str
    kind: str
    visible: bool = True
    row: int = 0
    col: int = 0
    row_span: int = 1
    col_span: int = 1
    options: PlotOptions = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        """Validate the slot and fill the default options.

        Raises:
            LiveViewConfigError: If a field is invalid, the kind is not
                registered or the options are of another kind.

        """
        if not isinstance(self.slot_id, str) or not self.slot_id:
            msg = f"slot_id debe ser un texto no vacío (se recibió {self.slot_id!r})"
            raise LiveViewConfigError(msg, field="slot_id")
        if self.kind not in PLOT_OPTIONS:
            msg = f"Tipo de gráfico desconocido: {self.kind!r}"
            raise LiveViewConfigError(msg, field="kind")
        if not isinstance(self.visible, bool):
            msg = "visible debe ser verdadero o falso"
            raise LiveViewConfigError(msg, field="visible")
        _check_int("row", self.row, 0, MAX_ROWS - 1)
        _check_int("col", self.col, 0, MAX_COLS - 1)
        _check_int("row_span", self.row_span, 1, MAX_ROWS - self.row)
        _check_int("col_span", self.col_span, 1, MAX_COLS - self.col)
        if self.options is None:
            object.__setattr__(self, "options", options_for(self.kind))
        elif type(self.options) is not PLOT_OPTIONS[self.kind]:
            msg = (
                f"Las opciones {type(self.options).__name__} no corresponden al "
                f"gráfico {self.kind!r}"
            )
            raise LiveViewConfigError(msg, field="options")

    def cells(self) -> set[tuple[int, int]]:
        """Return the grid cells the slot takes.

        Returns:
            ``(row, col)`` pairs.

        """
        return {
            (row, col)
            for row in range(self.row, self.row + self.row_span)
            for col in range(self.col, self.col + self.col_span)
        }

    def to_dict(self) -> dict[str, Any]:
        """Return the slot as a JSON-ready dictionary.

        Returns:
            The fields, with ``options`` as ``options.to_dict()``.

        """
        return {
            "slot_id": self.slot_id,
            "kind": self.kind,
            "visible": self.visible,
            "row": self.row,
            "col": self.col,
            "row_span": self.row_span,
            "col_span": self.col_span,
            "options": self.options.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build a slot from :meth:`to_dict` output.

        Args:
            data: Mapping with the fields; ``options`` may be missing.

        Returns:
            The validated slot.

        Raises:
            LiveViewConfigError: If ``data`` is invalid.

        """
        if not isinstance(data, Mapping):
            msg = f"Cada gráfico debe ser un diccionario, no {type(data).__name__}"
            raise LiveViewConfigError(msg, field="plots")
        known = {
            "slot_id", "kind", "visible", "row", "col", "row_span", "col_span",
            "options",
        }  # fmt: skip
        unknown = sorted(set(data) - known, key=str)
        if unknown:
            msg = "Claves desconocidas en un gráfico: " + ", ".join(map(str, unknown))
            raise LiveViewConfigError(msg, field=str(unknown[0]))
        values = dict(data)
        kind = values.get("kind")
        if not isinstance(kind, str):
            msg = f"kind debe ser un texto (se recibió {kind!r})"
            raise LiveViewConfigError(msg, field="kind")
        options = values.pop("options", None)
        return cls(**values, options=options_for(kind, options))


DEFAULT_PLOTS: tuple[PlotSlot, ...] = (
    PlotSlot("raw-1", "raw", row=0, options=RawOptions()),
    PlotSlot("transform-1", "transform", row=1, options=TransformOptions()),
    PlotSlot("peak_trace-1", "peak_trace", row=2, options=PeakTraceOptions()),
)
"""Raw signal, transform and peak trace, visible, in one column."""


@dataclass(frozen=True)
class LiveViewConfig:
    """Rate, plots and options of the live view, validated on creation.

    Attributes:
        refresh_rate_hz: Target rate, from 0.1 to 60 Hz.
        plots: Plots in the order of the layout.
        antialias: pyqtgraph antialiasing; doubles the cost of the curves.
        start_on_connect: Start the view when the spectrometer connects.
        capture_blocks: Blocks averaged by the background capture, 1 to 100.

    """

    refresh_rate_hz: float = 20.0
    plots: tuple[PlotSlot, ...] = field(default=DEFAULT_PLOTS)
    antialias: bool = False
    start_on_connect: bool = False
    capture_blocks: int = 10

    def __post_init__(self) -> None:
        """Validate ranges, unique ids and overlaps of the visible plots.

        Raises:
            LiveViewConfigError: If a field is invalid.

        """
        object.__setattr__(
            self, "refresh_rate_hz", check_refresh_rate(self.refresh_rate_hz)
        )
        check_capture_blocks(self.capture_blocks)
        for name in ("antialias", "start_on_connect"):
            if not isinstance(getattr(self, name), bool):
                msg = f"{name} debe ser verdadero o falso"
                raise LiveViewConfigError(msg, field=name)
        plots = tuple(self.plots)
        if not all(isinstance(slot, PlotSlot) for slot in plots):
            msg = "plots debe contener solo PlotSlot"
            raise LiveViewConfigError(msg, field="plots")
        ids = [slot.slot_id for slot in plots]
        if len(set(ids)) != len(ids):
            msg = "Hay gráficos con el mismo slot_id"
            raise LiveViewConfigError(msg, field="plots")
        taken: set[tuple[int, int]] = set()
        for slot in plots:
            if not slot.visible:
                continue
            cells = slot.cells()
            if cells & taken:
                msg = f"El gráfico {slot.slot_id} se superpone con otro"
                raise LiveViewConfigError(msg, field="plots")
            taken |= cells
        object.__setattr__(self, "plots", plots)

    def slot(self, slot_id: str) -> PlotSlot:
        """Return the slot with that id.

        Args:
            slot_id: Identifier of the slot.

        Returns:
            The slot.

        Raises:
            LiveViewConfigError: If there is no such slot.

        """
        for slot in self.plots:
            if slot.slot_id == slot_id:
                return slot
        msg = f"No hay un gráfico {slot_id!r}"
        raise LiveViewConfigError(msg, field="plots")

    def with_plot_options(self, slot_id: str, options: PlotOptions) -> Self:
        """Return a copy with new options for one slot.

        Args:
            slot_id: Identifier of the slot.
            options: Options of the slot's kind.

        Returns:
            The new configuration.

        Raises:
            LiveViewConfigError: If the slot does not exist or the options
                are of another kind.

        """
        target = self.slot(slot_id)
        new_slot = replace(target, options=options)
        plots = tuple(new_slot if slot is target else slot for slot in self.plots)
        return replace(self, plots=plots)

    def visible_plots(self) -> tuple[PlotSlot, ...]:
        """Return the visible slots in layout order (row, then column).

        Returns:
            The visible slots.

        """
        visible = (slot for slot in self.plots if slot.visible)
        return tuple(sorted(visible, key=lambda slot: (slot.row, slot.col)))

    def to_dict(self) -> dict[str, Any]:
        """Return the configuration as a JSON-ready dictionary.

        Returns:
            The fields, ``plots`` as a list of dictionaries, and
            ``"format_version": 1``.

        """
        return {
            "format_version": FORMAT_VERSION,
            "refresh_rate_hz": self.refresh_rate_hz,
            "plots": [slot.to_dict() for slot in self.plots],
            "antialias": self.antialias,
            "start_on_connect": self.start_on_connect,
            "capture_blocks": self.capture_blocks,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build a configuration from :meth:`to_dict` output.

        A slot with an unknown ``kind`` is skipped with a warning in the log,
        to tolerate a plot removed from the code. Missing keys take their
        default value.

        Args:
            data: Mapping written by :meth:`to_dict`.

        Returns:
            The validated configuration.

        Raises:
            LiveViewConfigError: If ``data`` is not a mapping, has another
                ``format_version``, unknown keys or invalid values.

        """
        if not isinstance(data, Mapping):
            msg = f"La configuración debe ser un diccionario, no {type(data).__name__}"
            raise LiveViewConfigError(msg, field="")
        values = dict(data)
        version = values.pop("format_version", FORMAT_VERSION)
        if version != FORMAT_VERSION:
            msg = f"Versión de formato no soportada: {version!r}"
            raise LiveViewConfigError(msg, field="format_version")
        known = {"refresh_rate_hz", "plots", "antialias", "start_on_connect",
                 "capture_blocks"}  # fmt: skip
        unknown = sorted(set(values) - known, key=str)
        if unknown:
            msg = "Claves desconocidas en la configuración: " + ", ".join(
                map(str, unknown)
            )
            raise LiveViewConfigError(msg, field=str(unknown[0]))
        if "plots" in values:
            raw_plots = values["plots"]
            if not isinstance(raw_plots, list | tuple):
                msg = "plots debe ser una lista"
                raise LiveViewConfigError(msg, field="plots")
            slots = []
            for item in raw_plots:
                kind = item.get("kind") if isinstance(item, Mapping) else None
                if isinstance(kind, str) and kind not in PLOT_OPTIONS:
                    logger.warning("Se omite el gráfico de tipo desconocido %r", kind)
                    continue
                slots.append(PlotSlot.from_dict(item))
            values["plots"] = tuple(slots)
        return cls(**values)

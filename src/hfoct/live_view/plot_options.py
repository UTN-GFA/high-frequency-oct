"""Options of each plot, as Model dataclasses, and their registry.

Every field declares in its ``metadata`` a Spanish label (``"label"``) and,
for numbers, a range (``"range"``), so the View builds the options form
without code of its own per plot. Enum fields list their choices with the
``label`` attribute of each member.
"""

import enum
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any, ClassVar, Self

from hfoct.live_view.errors import LiveViewConfigError


class LineChoice(enum.Enum):
    """Which line of a frame a plot shows."""

    LAST = "last"
    """The last line of the frame."""
    MEAN = "mean"
    """The mean of the lines of the frame."""

    @property
    def label(self) -> str:
        """Spanish name for the interface."""
        return {"last": "Última línea", "mean": "Promedio del frame"}[self.value]


def _option(
    default: object, label: str, value_range: tuple[float, float] | None = None
) -> Any:  # noqa: ANN401
    metadata: dict[str, object] = {"label": label}
    if value_range is not None:
        metadata["range"] = value_range
    return field(default=default, metadata=metadata)


@dataclass(frozen=True)
class PlotOptions:
    """Options common to every plot.

    Attributes:
        autoscale_y: Follow the data on the vertical axis (A7); without it,
            the range the user set with the mouse is kept.

    """

    kind: ClassVar[str] = ""

    autoscale_y: bool = _option(True, "Autoescala vertical")

    def __post_init__(self) -> None:
        """Check types and ranges with the field metadata.

        Raises:
            LiveViewConfigError: If a field has the wrong type or is out of
                range.

        """
        for item in fields(self):
            value = getattr(self, item.name)
            default = item.default
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    msg = f"{item.metadata['label']}: debe ser verdadero o falso"
                    raise LiveViewConfigError(msg, field=item.name)
            elif isinstance(default, enum.Enum):
                enum_type = type(default)
                if not isinstance(value, enum_type):
                    try:
                        value = enum_type(value)
                    except ValueError as error:
                        msg = f"{item.metadata['label']}: valor desconocido {value!r}"
                        raise LiveViewConfigError(msg, field=item.name) from error
                    object.__setattr__(self, item.name, value)
            elif isinstance(default, int | float):
                if isinstance(value, bool) or not isinstance(value, int | float):
                    msg = f"{item.metadata['label']}: debe ser un número"
                    raise LiveViewConfigError(msg, field=item.name)
                low, high = item.metadata.get("range", (-math.inf, math.inf))
                if not (math.isfinite(value) and low <= value <= high):
                    msg = (
                        f"{item.metadata['label']}: debe estar entre {low:g} y "
                        f"{high:g} (se recibió {value!r})"
                    )
                    raise LiveViewConfigError(msg, field=item.name)
                object.__setattr__(self, item.name, type(default)(value))

    def to_dict(self) -> dict[str, Any]:
        """Return the options as a JSON-ready dictionary.

        Returns:
            One key per field; enums as their value.

        """
        data: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            data[item.name] = value.value if isinstance(value, enum.Enum) else value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build the options from :meth:`to_dict` output.

        Missing keys take their default value.

        Args:
            data: Mapping with some or all of the field names.

        Returns:
            The validated options.

        Raises:
            LiveViewConfigError: If ``data`` is not a mapping, has unknown
                keys or invalid values.

        """
        if not isinstance(data, Mapping):
            msg = f"Las opciones deben ser un diccionario, no {type(data).__name__}"
            raise LiveViewConfigError(msg, field="options")
        known = {item.name for item in fields(cls)}
        unknown = sorted(set(data) - known, key=str)
        if unknown:
            msg = "Opciones desconocidas: " + ", ".join(map(str, unknown))
            raise LiveViewConfigError(msg, field=str(unknown[0]))
        return cls(**data)


@dataclass(frozen=True)
class RawOptions(PlotOptions):
    """Options of the raw signal against λ.

    Attributes:
        line: Last line or mean of the frame.

    """

    kind: ClassVar[str] = "raw"

    line: LineChoice = _option(LineChoice.LAST, "Línea mostrada")


@dataclass(frozen=True)
class TransformOptions(PlotOptions):
    """Options of the transform against OPD.

    Attributes:
        line: Last line or mean of the frame; the peak marker follows it.
        show_band_marks: Fix the x range to the band and mark the DC floor
            when the band includes it.

    """

    kind: ClassVar[str] = "transform"

    line: LineChoice = _option(LineChoice.LAST, "Línea mostrada")
    show_band_marks: bool = _option(True, "Marcas de la banda")


@dataclass(frozen=True)
class PeakTraceOptions(PlotOptions):
    """Options of the peak trace against time.

    Attributes:
        window_s: Time shown, from 0.5 to 60 s.
        show_edge_peaks: Draw the peaks on the edge of the band in a red
            series; without it they are omitted.

    """

    kind: ClassVar[str] = "peak_trace"

    window_s: float = _option(5.0, "Ventana (s)", (0.5, 60.0))
    show_edge_peaks: bool = _option(True, "Mostrar picos en el borde")


PLOT_OPTIONS: dict[str, type[PlotOptions]] = {
    options.kind: options
    for options in (RawOptions, TransformOptions, PeakTraceOptions)
}
"""Registry of the plot kinds known to the Model: kind -> options type."""


def options_for(kind: str, data: Mapping[str, Any] | None = None) -> PlotOptions:
    """Build the options of a registered kind.

    Args:
        kind: Registered plot kind.
        data: Output of ``to_dict()``; ``None`` gives the defaults.

    Returns:
        The options.

    Raises:
        LiveViewConfigError: If ``kind`` is not registered or ``data`` is
            invalid.

    """
    options_type = PLOT_OPTIONS.get(kind)
    if options_type is None:
        msg = f"Tipo de gráfico desconocido: {kind!r}"
        raise LiveViewConfigError(msg, field="kind")
    return options_type() if data is None else options_type.from_dict(data)

"""The ``LivePlot`` interface, its registry and the generated options form."""

import enum
import functools
import logging
import time
import weakref
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import fields
from typing import Any, ClassVar

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QWidget,
)

from hfoct.live_view.buffers import YRangeTracker
from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.plot_options import PLOT_OPTIONS, PlotOptions
from hfoct.processing import ResolvedConfig

logger = logging.getLogger(__name__)

PAUSED_OPACITY = 0.35
"""Opacity of a paused plot: it keeps the last frame, dimmed."""
CURVE_PEN = pg.mkPen("#4fc3f7", width=1)
EDGE_PEN = pg.mkPen("#ff5252", width=1)
MARK_PEN = pg.mkPen("#bdbdbd", width=1, style=pg.QtCore.Qt.PenStyle.DashLine)
PEAK_BRUSH = pg.mkBrush("#ffd54f")
EDGE_BRUSH = pg.mkBrush("#ff5252")


def weak_slot(method: Callable[..., Any]) -> Callable[..., None]:
    """Wrap a bound method so a Qt connection does not keep its object alive.

    A strong reference from a ``QObject`` back to the plot would make a
    cycle, which the cyclic collector may break in any thread.

    Args:
        method: Bound method.

    Returns:
        A callable that calls the method while its object lives.

    """
    ref = weakref.WeakMethod(method)

    def call(*_args: object) -> None:
        target = ref()
        if target is not None:
            target()

    return call


class LivePlot(ABC):
    """A plot of the live view: a ``pg.PlotItem`` fed with ``LiveFrame``.

    Subclasses set ``kind``, ``title`` and ``options_type``, implement
    :meth:`update` and :meth:`clear`, and register with :func:`register_plot`.
    ``update()`` runs in the interface thread with a target of ≤ 5 ms.
    """

    kind: ClassVar[str]
    title: ClassVar[str]
    options_type: ClassVar[type[PlotOptions]]

    def __init__(self, options: PlotOptions, *, antialias: bool = False) -> None:
        """Create the plot item.

        Args:
            options: Options of the plot's kind.
            antialias: Draw the curves with antialiasing.

        """
        self._check_options(options)
        self._options = options
        self._antialias = antialias
        self._paused: str | None = None
        self._yrange = YRangeTracker()
        self._item = pg.PlotItem()
        self._item.showGrid(x=True, y=True, alpha=0.2)
        for name in ("left", "bottom"):
            self._item.getAxis(name).enableAutoSIPrefix(False)
        menu = self._item.getViewBox().menu
        if menu is not None:
            action = menu.addAction("Limpiar")
            action.triggered.connect(weak_slot(self.clear))
        self._apply_autoscale()

    # -- interface ---------------------------------------------------------------

    @property
    def item(self) -> pg.PlotItem:
        """The item the plot area adds to its layout."""
        return self._item

    @property
    def options(self) -> PlotOptions:
        """Options in force."""
        return self._options

    def set_options(self, options: PlotOptions) -> None:
        """Apply new options.

        Args:
            options: Options of the plot's kind.

        """
        self._check_options(options)
        self._options = options
        self._apply_autoscale()
        self._options_changed()

    def on_resolved(self, resolved: ResolvedConfig | None) -> None:
        """Follow a new processing configuration (axes, band marks).

        Args:
            resolved: Configuration in force, or ``None`` without
                ``Processor``.

        """

    @abstractmethod
    def update(self, frame: LiveFrame) -> None:
        """Draw a frame. Accepts 0 lines, ``NaN`` peaks and edge peaks.

        Args:
            frame: Frame accepted by the session.

        """

    @abstractmethod
    def clear(self) -> None:
        """Empty the plot and its history."""

    def set_paused(self, reason: str | None) -> None:
        """Dim the plot while paused, keeping the last frame.

        Args:
            reason: Text of the pause, or ``None`` to restore it.

        """
        self._paused = reason
        self._item.setOpacity(PAUSED_OPACITY if reason else 1.0)

    # -- helpers -------------------------------------------------------------------

    def _check_options(self, options: PlotOptions) -> None:
        if type(options) is not self.options_type:
            msg = (
                f"{type(self).__name__} needs {self.options_type.__name__}, "
                f"got {type(options).__name__}"
            )
            raise TypeError(msg)

    def _options_changed(self) -> None:
        """Hook for subclasses when the options change."""

    def _apply_autoscale(self) -> None:
        # The vertical autoscale is ours (A7), never pyqtgraph's per frame.
        self._item.enableAutoRange(axis="y", enable=False)
        self._yrange.reset()

    def _curve(self, pen: Any = CURVE_PEN) -> pg.PlotDataItem:  # noqa: ANN401
        curve = pg.PlotDataItem(pen=pen, antialias=self._antialias)
        curve.setClipToView(True)
        self._item.addItem(curve)
        return curve

    def _autoscale(self, *arrays: np.ndarray) -> None:
        if not self._options.autoscale_y:
            return
        low, high = np.inf, -np.inf
        for array in arrays:
            if array.size:
                finite = array[np.isfinite(array)]
                if finite.size:
                    low = min(low, float(finite.min()))
                    high = max(high, float(finite.max()))
        new = self._yrange.update(low, high, time.monotonic())
        if new is not None:
            self._item.setYRange(*new, padding=0)


PLOT_TYPES: dict[str, type[LivePlot]] = {}
"""Registry of the plot classes: kind -> class."""


def register_plot[T: type[LivePlot]](cls: T) -> T:
    """Add a plot class to ``PLOT_TYPES``; usable as a decorator.

    Args:
        cls: Subclass of ``LivePlot`` whose ``options_type`` is registered in
            ``PLOT_OPTIONS`` under its ``kind``.

    Returns:
        The class.

    Raises:
        TypeError: If the class or its options are not registered in the
            Model.

    """
    if not issubclass(cls, LivePlot):
        msg = f"{cls!r} is not a LivePlot"
        raise TypeError(msg)
    if PLOT_OPTIONS.get(cls.kind) is not cls.options_type:
        msg = f"{cls.__name__}: the options of {cls.kind!r} are not in PLOT_OPTIONS"
        raise TypeError(msg)
    PLOT_TYPES[cls.kind] = cls
    return cls


class OptionsForm(QWidget):
    """Form of a ``PlotOptions``, generated from the metadata of its fields."""

    def __init__(self, options: PlotOptions, parent: QWidget | None = None) -> None:
        """Build one control per field: check box, combo box or number.

        Args:
            options: Options to edit.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._type = type(options)
        self._getters: dict[str, Callable[[], object]] = {}
        layout = QFormLayout(self)
        for item in fields(options):
            value = getattr(options, item.name)
            label = item.metadata.get("label", item.name)
            if isinstance(value, bool):
                box = QCheckBox()
                box.setChecked(value)
                box.setObjectName(item.name)
                layout.addRow(label, box)
                self._getters[item.name] = box.isChecked
            elif isinstance(value, enum.Enum):
                combo = QComboBox()
                combo.setObjectName(item.name)
                for member in type(value):
                    combo.addItem(getattr(member, "label", member.name), member)
                combo.setCurrentIndex(list(type(value)).index(value))
                layout.addRow(label, combo)
                self._getters[item.name] = combo.currentData
            else:
                spin = QDoubleSpinBox()
                spin.setObjectName(item.name)
                low, high = item.metadata.get("range", (-1e9, 1e9))
                spin.setRange(low, high)
                spin.setDecimals(1)
                spin.setValue(float(value))
                layout.addRow(label, spin)
                self._getters[item.name] = functools.partial(_spin_value, spin)

    def options(self) -> PlotOptions:
        """Return the options typed in the form.

        Returns:
            New options of the same type.

        Raises:
            LiveViewConfigError: If a value is invalid.

        """
        return self._type(**{name: get() for name, get in self._getters.items()})


def _spin_value(spin: QDoubleSpinBox) -> float:
    return spin.value()


def options_form(options: PlotOptions, parent: QWidget | None = None) -> OptionsForm:
    """Build the form of some plot options.

    Args:
        options: Options to edit.
        parent: Qt parent.

    Returns:
        The form; ``form.options()`` reads it back.

    """
    return OptionsForm(options, parent)

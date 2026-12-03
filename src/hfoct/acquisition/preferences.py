"""Section of the application preferences that belongs to the acquisition."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hfoct.acquisition.config import MeasurementConfig
from hfoct.acquisition.errors import MeasurementConfigError
from hfoct.acquisition.plan import CostModel

DEFAULT_DATA_ROOT_NAME = "hfoct-datos"
_KEYS = {"data_root", "operator", "last_config", "cost"}


def default_data_root() -> Path:
    """Return the default folder of the measurements, outside the repository.

    Returns:
        ``~/hfoct-datos``.

    """
    return Path.home() / DEFAULT_DATA_ROOT_NAME


@dataclass(frozen=True, eq=False)
class AcquisitionPreferences:
    """What the application remembers about the acquisition between runs.

    Attributes:
        data_root: Folder of the measurements.
        operator: Last operator, offered for the next measurement.
        last_config: Last configuration edited, or ``None``.
        cost: Coefficients of the estimates.

    """

    data_root: str = field(default_factory=lambda: str(default_data_root()))
    operator: str = ""
    last_config: MeasurementConfig | None = None
    cost: CostModel = field(default_factory=CostModel)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary.

        Returns:
            A dictionary that :meth:`from_dict` accepts.

        """
        return {
            "data_root": self.data_root,
            "operator": self.operator,
            "last_config": (
                self.last_config.to_dict() if self.last_config is not None else None
            ),
            "cost": self.cost.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: object) -> "AcquisitionPreferences":
        """Build the preferences from :meth:`to_dict` output.

        Missing keys take their default value.

        Args:
            data: The parsed JSON section.

        Returns:
            The preferences.

        Raises:
            ValueError: If the section is invalid; the application discards it
                with a warning.

        """
        if not isinstance(data, dict):
            msg = f"La sección de adquisición debe ser un objeto (se recibió {data!r})"
            raise ValueError(msg)  # noqa: TRY004
        unknown = sorted(set(data) - _KEYS)
        if unknown:
            msg = f"La sección de adquisición tiene claves desconocidas: {unknown}"
            raise ValueError(msg)
        defaults = cls()
        data_root = data.get("data_root", defaults.data_root)
        operator = data.get("operator", defaults.operator)
        if not isinstance(data_root, str) or not isinstance(operator, str):
            msg = "data_root y operator deben ser textos"
            raise ValueError(msg)
        last = data.get("last_config")
        try:
            last_config = (
                MeasurementConfig.from_dict(last) if last is not None else None
            )
        except MeasurementConfigError as error:
            msg = f"La última configuración es inválida: {error}"
            raise ValueError(msg) from error
        cost_data = data.get("cost")
        cost = CostModel.from_dict(cost_data) if cost_data is not None else CostModel()
        return cls(
            data_root=data_root, operator=operator, last_config=last_config, cost=cost
        )

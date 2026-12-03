"""Editable draft of the processing panel, possibly invalid while typing."""

from dataclasses import dataclass

from hfoct.live_view.errors import LiveViewConfigError
from hfoct.processing import ProcessingConfig, ResolvedConfig

DISCRETIZATIONS = ("bins", "step")
"""``"bins"`` fixes ``length_opd``; ``"step"`` fixes the nm per bin."""


@dataclass(frozen=True)
class ProcessingDraft:
    """What the user typed in the processing panel, in nm.

    ``None`` means "automatic" for the band, the bins and the source FWHM.

    Attributes:
        min_opd_nm: Lower edge of the band.
        max_opd_nm: Upper edge of the band.
        discretization: ``"bins"`` or ``"step"``.
        length_opd: Bins, used with ``"bins"``.
        opd_step_nm: nm per bin, used with ``"step"``.
        dc_rejection_factor: DC floor in multiples of the axial resolution.
        source_fwhm_nm: FWHM of the source, or ``None``.

    """

    min_opd_nm: float | None = None
    max_opd_nm: float | None = None
    discretization: str = "bins"
    length_opd: int | None = None
    opd_step_nm: float | None = None
    dc_rejection_factor: float = 2.0
    source_fwhm_nm: float | None = None

    def __post_init__(self) -> None:
        """Check the discretization mode.

        Raises:
            LiveViewConfigError: If it is not ``"bins"`` or ``"step"``.

        """
        if self.discretization not in DISCRETIZATIONS:
            msg = f"Discretización desconocida: {self.discretization!r}"
            raise LiveViewConfigError(msg, field="discretization")

    @classmethod
    def from_config(
        cls,
        config: ProcessingConfig,
        *,
        discretization: str = "bins",
        resolved: ResolvedConfig | None = None,
    ) -> "ProcessingDraft":
        """Build the draft of a configuration.

        Args:
            config: Configuration in force.
            discretization: Mode of the draft. With ``"step"``, the band and
                the step are taken from ``resolved`` when given.
            resolved: The resolved configuration, for the step mode.

        Returns:
            The draft.

        """
        min_opd, max_opd = config.min_opd_nm, config.max_opd_nm
        step = None
        if discretization == "step" and resolved is not None:
            min_opd, max_opd = resolved.min_opd_nm, resolved.max_opd_nm
            step = resolved.opd_step_nm
        return cls(
            min_opd_nm=min_opd,
            max_opd_nm=max_opd,
            discretization=discretization,
            length_opd=config.length_opd,
            opd_step_nm=step,
            dc_rejection_factor=config.dc_rejection_factor,
            source_fwhm_nm=config.source_fwhm_nm,
        )

    def to_config(self, background_mode: str) -> ProcessingConfig:
        """Build the ``ProcessingConfig`` of the draft.

        Args:
            background_mode: Mode of the configuration in force, which the
                panel applies apart.

        Returns:
            The configuration. With ``"step"``, built with
            ``ProcessingConfig.with_opd_step()``.

        Raises:
            ProcessingConfigError: If a value is invalid (C1–C4, C8).
            LiveViewConfigError: If the step mode lacks the band
                (``field="min_opd_nm"`` or ``"max_opd_nm"``) or the step
                (``field="opd_step_nm"``).

        """
        others = {
            "dc_rejection_factor": self.dc_rejection_factor,
            "source_fwhm_nm": self.source_fwhm_nm,
            "background_mode": background_mode,
        }
        if self.discretization == "bins":
            return ProcessingConfig(
                min_opd_nm=self.min_opd_nm,
                max_opd_nm=self.max_opd_nm,
                length_opd=self.length_opd,
                **others,
            )
        if self.min_opd_nm is None or self.max_opd_nm is None:
            field = "min_opd_nm" if self.min_opd_nm is None else "max_opd_nm"
            msg = "Para fijar el paso hay que dar la banda completa"
            raise LiveViewConfigError(msg, field=field)
        if self.opd_step_nm is None:
            msg = "Falta el paso en nm"
            raise LiveViewConfigError(msg, field="opd_step_nm")
        return ProcessingConfig.with_opd_step(
            self.opd_step_nm, self.min_opd_nm, self.max_opd_nm, **others
        )

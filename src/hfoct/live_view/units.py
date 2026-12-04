"""Unit conversions and number formatting for the texts of the live view."""

import math

NM_PER_UM = 1e3
"""Nanometres per micrometre: the View shows the OPD in µm."""
MS_PER_S = 1e3
"""Milliseconds per second."""
_GROUP_SEPARATOR = " "  # no-break space: «6 813» never splits


def format_number(value: float, decimals: int = 0) -> str:
    """Format a number the Spanish way: decimal comma and grouped thousands.

    Args:
        value: Number to format.
        decimals: Digits after the comma.

    Returns:
        For example ``"6 813,10"``; ``"—"`` for ``NaN`` or ``None``.

    """
    if value is None or not math.isfinite(value):
        return "—"
    text = f"{value:,.{decimals}f}"
    return text.replace(",", _GROUP_SEPARATOR).replace(".", ",")


def um(value_nm: float, decimals: int = 1) -> str:
    """Format an OPD given in nm as µm, without the unit.

    Args:
        value_nm: Value in nm.
        decimals: Digits after the comma.

    Returns:
        The number in µm.

    """
    return format_number(value_nm / NM_PER_UM, decimals)

"""Live psychrometric dew-point and safe supply-temperature bounds (CO-35).

Replaces constant dew-point limits with live Magnus-Tetens / Alduchov-Eskridge
psychrometrics so recommended supply temperatures never come within the
required condensation margin (default 2.0 C) of the live hall dew point.
"""

from __future__ import annotations

import math


def dew_point_c(t_amb_c: float, rh_pct: float) -> float:
    """Compute exact dew point temperature [C] using Alduchov-Eskridge (1996) Magnus coefficients.

    Valid over T in [-40, 60] C and RH in (0, 100]% with accuracy < 0.05 C.
    """
    if not (math.isfinite(t_amb_c) and math.isfinite(rh_pct)):
        raise ValueError("t_amb_c and rh_pct must be finite numbers")
    if rh_pct <= 0.0 or rh_pct > 100.0:
        raise ValueError(f"rh_pct out of physical range (0, 100]: {rh_pct}")
    if t_amb_c < -40.0 or t_amb_c > 65.0:
        raise ValueError(f"t_amb_c out of psychrometric range [-40, 65] C: {t_amb_c}")

    a = 17.625
    b = 243.04
    gamma = math.log(rh_pct / 100.0) + (a * t_amb_c) / (b + t_amb_c)
    return (b * gamma) / (a - gamma)


def min_safe_supply_temp_c(
    t_amb_c: float,
    rh_pct: float,
    margin_c: float = 2.0,
    floor_c: float = 12.0,
) -> float:
    """Return minimum supply temperature [C] keeping >= margin_c above live dew point."""
    if margin_c < 0.0:
        raise ValueError("margin_c must be non-negative")
    return max(floor_c, dew_point_c(t_amb_c, rh_pct) + margin_c)


def wet_bulb_approx_c(t_amb_c: float, rh_pct: float) -> float:
    """Stull (2011) empirical wet-bulb temperature [C] accurate to ~0.3 C for cooling tower sizing."""
    if not (math.isfinite(t_amb_c) and math.isfinite(rh_pct)):
        raise ValueError("t_amb_c and rh_pct must be finite numbers")
    rh = max(5.0, min(100.0, rh_pct))
    t = t_amb_c
    return (
        t * math.atan(0.151977 * math.sqrt(rh + 8.313659))
        + math.atan(t + rh)
        - math.atan(rh - 1.676331)
        + 0.00391838 * (rh ** 1.5) * math.atan(0.023101 * rh)
        - 4.686035
    )

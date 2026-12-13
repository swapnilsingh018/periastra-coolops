"""Hardware and physical constant provenance registry (Tickets CO-17, CO-18).

Every physical or hardware constant driving thermal predictions or modelled
economic savings carries an explicit citation or an explicit Stage-3
unmeasured sensitivity range. Modelled savings are always reported as ranges
across the silicon leakage sensitivity band rather than a single point number.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ConstantSpec:
    name: str
    value: float
    low: float
    high: float
    unit: str
    source: str
    status: str  # "LITERATURE" | "STANDARD_SPEC" | "ASSUMED_UNMEASURED_STAGE3"
    notes: str = ""


CONSTANT_REGISTRY: dict[str, ConstantSpec] = {
    "cu_11000_k_w_mk": ConstantSpec(
        name="cu_11000_k_w_mk",
        value=391.0,
        low=385.0,
        high=398.0,
        unit="W/(m*K)",
        source="Incropera & DeWitt, Fundamentals of Heat and Mass Transfer (Cu-11000 ETP @ 300-350 K)",
        status="LITERATURE",
    ),
    "si_k_w_mk": ConstantSpec(
        name="si_k_w_mk",
        value=130.0,
        low=118.0,
        high=148.0,
        unit="W/(m*K)",
        source="Glassbrenner & Slack (1964), Phys. Rev. 134, A1058 (monocrystalline Si @ 330-350 K)",
        status="LITERATURE",
    ),
    "pg25_cp_j_kgk": ConstantSpec(
        name="pg25_cp_j_kgk",
        value=3935.0,
        low=3900.0,
        high=3970.0,
        unit="J/(kg*K)",
        source="ASHRAE Handbook of Fundamentals, Ch. 31 (25% wt propylene glycol @ 25-40 C)",
        status="LITERATURE",
    ),
    "water_cp_j_kgk": ConstantSpec(
        name="water_cp_j_kgk",
        value=4180.0,
        low=4178.0,
        high=4186.0,
        unit="J/(kg*K)",
        source="IAPWS-95 / NIST Chemistry WebBook (liquid water @ 20-60 C, 1-3 bar)",
        status="LITERATURE",
    ),
    "cmos_leakage_gamma_per_c": ConstantSpec(
        name="cmos_leakage_gamma_per_c",
        value=0.022,
        low=0.0044,
        high=0.032,
        unit="1/C",
        source="Unmeasured for target GPU class; default spans 0.2x to 1.45x nominal Arrhenius subthreshold scaling",
        status="ASSUMED_UNMEASURED_STAGE3",
        notes="~89% of modelled cooling savings depends on this constant; MUST be replaced by Stage 3 measurements on >=3 target GPUs.",
    ),
    "cmos_leakage_base_frac": ConstantSpec(
        name="cmos_leakage_base_frac",
        value=0.14,
        low=0.06,
        high=0.22,
        unit="fraction_of_tdp_at_65C",
        source="Unmeasured for target GPU class; placeholder range for 4nm-class high-power accelerators",
        status="ASSUMED_UNMEASURED_STAGE3",
        notes="Requires direct GPU power vs. temperature curve characterization in Stage 3.",
    ),
    "hbm_refresh_doubling_c": ConstantSpec(
        name="hbm_refresh_doubling_c",
        value=10.0,
        low=8.0,
        high=12.0,
        unit="C",
        source="JEDEC JESD235 / HBM3-HBM4 extended temperature refresh rate halving above 85 C",
        status="STANDARD_SPEC",
    ),
    "hbm_hard_limit_c": ConstantSpec(
        name="hbm_hard_limit_c",
        value=85.0,
        low=85.0,
        high=85.0,
        unit="C",
        source="JEDEC HBM thermal envelope (standard refresh ceiling)",
        status="STANDARD_SPEC",
    ),
    "gpu_tj_hard_limit_c": ConstantSpec(
        name="gpu_tj_hard_limit_c",
        value=85.0,
        low=83.0,
        high=88.0,
        unit="C",
        source="Conservative DLC accelerator throttling ceiling (site-configurable)",
        status="STANDARD_SPEC",
    ),
    "chiller_cop_ref_ahri": ConstantSpec(
        name="chiller_cop_ref_ahri",
        value=5.6,
        low=4.5,
        high=6.8,
        unit="W_th/W_e",
        source="AHRI 550/590 water-cooled centrifugal chiller IPLV envelope",
        status="LITERATURE",
    ),
    "pump_affinity_exponent": ConstantSpec(
        name="pump_affinity_exponent",
        value=2.75,
        low=2.4,
        high=3.0,
        unit="dimensionless",
        source="Centrifugal VFD pump affinity law with finite static head & VFD losses",
        status="LITERATURE",
    ),
}


def provenance_export() -> dict[str, dict[str, Any]]:
    """Return full machine-readable constant provenance registry."""
    return {k: asdict(v) for k, v in CONSTANT_REGISTRY.items()}


def report_savings_range(
    savings_low_leak: float,
    savings_nominal_leak: float,
    savings_high_leak: float,
    unit: str = "USD/rack-yr",
    baseline_name: str = "pump_trip_safe_weather_reset",
) -> dict[str, Any]:
    """Always report modelled savings as an explicit sensitivity range (CO-18)."""
    lo = min(savings_low_leak, savings_nominal_leak, savings_high_leak)
    hi = max(savings_low_leak, savings_nominal_leak, savings_high_leak)
    return {
        "status": "MODELLED_RANGE_NOT_MEASURED",
        "physical_facility_validated": False,
        "baseline": baseline_name,
        "unit": unit,
        "range_low": round(lo, 2),
        "nominal": round(savings_nominal_leak, 2),
        "range_high": round(hi, 2),
        "dominant_unmeasured_constant": "cmos_leakage_gamma_per_c",
        "leakage_gamma_range_per_c": [
            CONSTANT_REGISTRY["cmos_leakage_gamma_per_c"].low,
            CONSTANT_REGISTRY["cmos_leakage_gamma_per_c"].value,
            CONSTANT_REGISTRY["cmos_leakage_gamma_per_c"].high,
        ],
        "disclosure": (
            "Simulated range across unmeasured silicon leakage sensitivity; "
            "requires Stage 3 GPU characterization and Stage 5 metered 8-week switchback test."
        ),
    }

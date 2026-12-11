"""Periastra CoolOps — Physics-Exact AI Data-Center Liquid-Cooling, Silicon-Leakage & Grid-TOU Co-Optimizer."""

from .certificates import CERT_SCHEMA, sign_certificate, verify_certificate
from .climates import (
    DATA_CENTER_HUBS,
    DataCenterHub,
    HourlyEnvironment,
    generate_year_profile,
    get_hub,
    list_hubs,
)
from .financials import run_campus_audit, run_global_matrix_benchmark
from .hardware import RACK_PLATFORMS, RackPlatform, get_rack_platform, list_rack_platforms
from .optimizer import (
    STRATEGIES,
    OptimizationDecision,
    optimize_single_hour,
    run_schedule_simulation,
)
from .physics import (
    FaultTransientResult,
    RackOperatingState,
    evaluate_rack_steady,
    simulate_n1_fault_transient,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "CERT_SCHEMA",
    "DATA_CENTER_HUBS",
    "RACK_PLATFORMS",
    "STRATEGIES",
    "DataCenterHub",
    "FaultTransientResult",
    "HourlyEnvironment",
    "OptimizationDecision",
    "RackOperatingState",
    "RackPlatform",
    "evaluate_rack_steady",
    "generate_year_profile",
    "get_hub",
    "get_rack_platform",
    "list_hubs",
    "list_rack_platforms",
    "optimize_single_hour",
    "run_campus_audit",
    "run_global_matrix_benchmark",
    "run_schedule_simulation",
    "sign_certificate",
    "simulate_n1_fault_transient",
    "verify_certificate",
]

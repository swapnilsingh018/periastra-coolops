"""Periastra CoolOps v0.2.0 — Enterprise AI Data-Center Liquid-Cooling, Silicon-Leakage & Grid-TOU Co-Optimizer."""

from .calibration import (
    BMSTelemetryPoint,
    calibrate_rack_from_telemetry,
    generate_realistic_bms_telemetry,
    load_bms_telemetry_csv,
    load_epw_weather,
    run_shadow_mode_replay,
)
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
from .fleet import CDUZoneConfig, build_heterogeneous_cluster, optimize_heterogeneous_fleet
from .hardware import RACK_PLATFORMS, RackPlatform, get_rack_platform, list_rack_platforms
from .mpc import MPCHourAction, solve_receding_horizon_mpc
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
from .protocols import (
    ChainedAuditLedger,
    SafetyInterlockConfig,
    SafetySupervisor,
    build_redfish_patch_and_modbus,
    parse_redfish_cdu_telemetry,
)
from .reporting import render_executive_html_report, write_executive_html_report
from .thermophysics import (
    SUPPORTED_COOLANTS,
    FluidProperties,
    ahri_chiller_cop,
    ashrae_reference_table,
    dew_point_c,
    evaporative_water_liters_per_hr,
    fluid_properties,
    gnielinski_nusselt,
    haaland_friction_factor,
    minimum_condensation_safe_tsup,
)
from .validation import run_full_validation_suite

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "BMSTelemetryPoint",
    "CDUZoneConfig",
    "CERT_SCHEMA",
    "ChainedAuditLedger",
    "DATA_CENTER_HUBS",
    "DataCenterHub",
    "FaultTransientResult",
    "FluidProperties",
    "HourlyEnvironment",
    "MPCHourAction",
    "OptimizationDecision",
    "RACK_PLATFORMS",
    "RackOperatingState",
    "RackPlatform",
    "STRATEGIES",
    "SUPPORTED_COOLANTS",
    "SafetyInterlockConfig",
    "SafetySupervisor",
    "ahri_chiller_cop",
    "ashrae_reference_table",
    "build_heterogeneous_cluster",
    "build_redfish_patch_and_modbus",
    "calibrate_rack_from_telemetry",
    "dew_point_c",
    "evaporative_water_liters_per_hr",
    "evaluate_rack_steady",
    "fluid_properties",
    "generate_realistic_bms_telemetry",
    "generate_year_profile",
    "get_hub",
    "get_rack_platform",
    "gnielinski_nusselt",
    "haaland_friction_factor",
    "list_hubs",
    "list_rack_platforms",
    "load_bms_telemetry_csv",
    "load_epw_weather",
    "minimum_condensation_safe_tsup",
    "optimize_heterogeneous_fleet",
    "optimize_single_hour",
    "parse_redfish_cdu_telemetry",
    "render_executive_html_report",
    "run_campus_audit",
    "run_full_validation_suite",
    "run_global_matrix_benchmark",
    "run_schedule_simulation",
    "run_shadow_mode_replay",
    "sign_certificate",
    "simulate_n1_fault_transient",
    "solve_receding_horizon_mpc",
    "verify_certificate",
    "write_executive_html_report",
]

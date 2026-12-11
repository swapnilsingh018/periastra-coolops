"""Periastra CoolOps v0.4.0 — High-Detail 3D CAD, Navier-Stokes CHT CFD, Closed-Loop MPC & AI Data-Center Co-Optimizer."""

from .cad import (
    ColdPlateCADSpec,
    RackCDUCADSpec,
    build_coldplate_cad,
    build_rack_cdu_cad,
    compute_cad_metrology,
    export_full_cad_package,
    verify_watertight_solid,
)
from .cad_viewer import render_cad_validation_html, write_cad_validation_html
from .calibration import (
    BMSTelemetryPoint,
    calibrate_rack_from_telemetry,
    generate_realistic_bms_telemetry,
    load_bms_telemetry_csv,
    load_epw_weather,
    run_shadow_mode_replay,
)
from .certificates import CERT_SCHEMA, sign_certificate, verify_certificate
from .cfd3d import (
    run_3grid_gci_study,
    solve_coldplate_3d_cht,
    solve_rack_manifold_hydraulics,
    validate_coolops_against_3d_cht,
)
from .cfd_ns import run_ns_cfd_3grid_gci, solve_microchannel_ns_cht
from .climates import (
    DATA_CENTER_HUBS,
    DataCenterHub,
    HourlyEnvironment,
    generate_year_profile,
    get_hub,
    list_hubs,
)
from .closed_loop_analysis import run_closed_loop_cfd_plant_analysis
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
from .software_benchmark import run_software_comparison_benchmark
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

__version__ = "0.4.0"

__all__ = [
    "__version__",
    "BMSTelemetryPoint",
    "CDUZoneConfig",
    "CERT_SCHEMA",
    "ChainedAuditLedger",
    "ColdPlateCADSpec",
    "DATA_CENTER_HUBS",
    "DataCenterHub",
    "FaultTransientResult",
    "FluidProperties",
    "HourlyEnvironment",
    "MPCHourAction",
    "OptimizationDecision",
    "RACK_PLATFORMS",
    "RackCDUCADSpec",
    "RackOperatingState",
    "RackPlatform",
    "STRATEGIES",
    "SUPPORTED_COOLANTS",
    "SafetyInterlockConfig",
    "SafetySupervisor",
    "ahri_chiller_cop",
    "ashrae_reference_table",
    "build_coldplate_cad",
    "build_heterogeneous_cluster",
    "build_rack_cdu_cad",
    "build_redfish_patch_and_modbus",
    "calibrate_rack_from_telemetry",
    "compute_cad_metrology",
    "dew_point_c",
    "evaporative_water_liters_per_hr",
    "evaluate_rack_steady",
    "export_full_cad_package",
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
    "render_cad_validation_html",
    "render_executive_html_report",
    "run_3grid_gci_study",
    "run_campus_audit",
    "run_closed_loop_cfd_plant_analysis",
    "run_full_validation_suite",
    "run_global_matrix_benchmark",
    "run_ns_cfd_3grid_gci",
    "run_schedule_simulation",
    "run_shadow_mode_replay",
    "run_software_comparison_benchmark",
    "sign_certificate",
    "simulate_n1_fault_transient",
    "solve_coldplate_3d_cht",
    "solve_microchannel_ns_cht",
    "solve_rack_manifold_hydraulics",
    "solve_receding_horizon_mpc",
    "validate_coolops_against_3d_cht",
    "verify_certificate",
    "verify_watertight_solid",
    "write_cad_validation_html",
    "write_executive_html_report",
]

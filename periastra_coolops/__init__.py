"""Periastra CoolOps v0.5.1 — Industrial-Grade Liquid-Cooling Digital Twin, Fin-Efficiency CHT, 13-Mode Safety Guard, Production OT Connectors (Modbus-TCP/Redfish/SQLite/RBAC) & IPMVP M&V Suite."""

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
from .economics_mv import run_ipmvp_realistic_economics_audit
from .experimental_validation import run_experimental_literature_validation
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
from .ot_production import (
    LoopbackModbusPLCServer,
    ModbusTCPClient,
    ModelCalibrationRegistry,
    PersistentSQLiteAuditLedger,
    RedfishHTTPClient,
    RoleBasedAccessGate,
    SwitchbackInterval,
    run_switchback_ipmvp_mv_regression,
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
from .safety_suite import (
    IndustrialSafetyConfig,
    IndustrialSafetyGuard,
    run_11_mode_safety_fault_injection,
)
from .software_benchmark import run_software_comparison_benchmark
from .stress_envelope import (
    run_comprehensive_stress_envelope,
    run_discrete_multichiller_staging_check,
    run_monte_carlo_joint_uncertainty,
)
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
    skived_fin_footprint_htc,
)
from .uncertainty import (
    FacilityTelemetryRecord,
    InstrumentUncertainty,
    audit_telemetry_quality,
    evaluate_ood_abstention,
    load_facility_telemetry_csv,
    propagate_measurement_uncertainty,
    run_blind_out_of_sample_audit,
)
from .validation import run_full_validation_suite

__version__ = "0.5.1"

__all__ = [
    "__version__",
    "BMSTelemetryPoint",
    "CDUZoneConfig",
    "CERT_SCHEMA",
    "ChainedAuditLedger",
    "ColdPlateCADSpec",
    "DATA_CENTER_HUBS",
    "DataCenterHub",
    "FacilityTelemetryRecord",
    "FaultTransientResult",
    "FluidProperties",
    "HourlyEnvironment",
    "IndustrialSafetyConfig",
    "IndustrialSafetyGuard",
    "InstrumentUncertainty",
    "LoopbackModbusPLCServer",
    "MPCHourAction",
    "ModbusTCPClient",
    "ModelCalibrationRegistry",
    "OptimizationDecision",
    "PersistentSQLiteAuditLedger",
    "RACK_PLATFORMS",
    "RackCDUCADSpec",
    "RackOperatingState",
    "RackPlatform",
    "RedfishHTTPClient",
    "RoleBasedAccessGate",
    "STRATEGIES",
    "SUPPORTED_COOLANTS",
    "SafetyInterlockConfig",
    "SafetySupervisor",
    "SwitchbackInterval",
    "ahri_chiller_cop",
    "ashrae_reference_table",
    "audit_telemetry_quality",
    "build_coldplate_cad",
    "build_heterogeneous_cluster",
    "build_rack_cdu_cad",
    "build_redfish_patch_and_modbus",
    "calibrate_rack_from_telemetry",
    "compute_cad_metrology",
    "dew_point_c",
    "evaporative_water_liters_per_hr",
    "evaluate_ood_abstention",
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
    "load_facility_telemetry_csv",
    "minimum_condensation_safe_tsup",
    "optimize_heterogeneous_fleet",
    "optimize_single_hour",
    "parse_redfish_cdu_telemetry",
    "propagate_measurement_uncertainty",
    "render_cad_validation_html",
    "render_executive_html_report",
    "run_11_mode_safety_fault_injection",
    "run_3grid_gci_study",
    "run_blind_out_of_sample_audit",
    "run_campus_audit",
    "run_closed_loop_cfd_plant_analysis",
    "run_comprehensive_stress_envelope",
    "run_discrete_multichiller_staging_check",
    "run_experimental_literature_validation",
    "run_full_validation_suite",
    "run_global_matrix_benchmark",
    "run_ipmvp_realistic_economics_audit",
    "run_monte_carlo_joint_uncertainty",
    "run_ns_cfd_3grid_gci",
    "run_schedule_simulation",
    "run_shadow_mode_replay",
    "run_software_comparison_benchmark",
    "run_switchback_ipmvp_mv_regression",
    "sign_certificate",
    "simulate_n1_fault_transient",
    "skived_fin_footprint_htc",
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

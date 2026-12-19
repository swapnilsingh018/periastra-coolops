"""Periastra CoolOps v1.0.0 — Stage 1–6 Software, Protocols, Multi-Rack Pod MPC, Sub-Second Burst & Live Collectors.

Pre-hardware, zero-dependency liquid-cooling thermal twin, strict telemetry
validator, read-only Modbus-TCP & Redfish wire collectors, multi-channel fault
diagnosis engine, calibrated conformal safety gate, receding-horizon multi-rack
Pod MPC co-optimizer, sub-second AI training burst transient solver, cryptographic
OT write path, OpenFOAM case generator + 2D FVM CHT, Prometheus metrics, and
Pillar E federated fleet adaptation.

Honesty invariants (Non-Negotiable Guidelines #1–#19):
- PHYSICAL_FACILITY_VALIDATED is strictly False until Stage 3 hardware & live
  site telemetry validation gates pass and are signed off externally.
- DEFAULT_AUTHORITY_MODE is strictly READ_ONLY_ADVISORY.
"""

from __future__ import annotations

__version__ = "1.0.0"
PHYSICAL_FACILITY_VALIDATED: bool = False
DEFAULT_AUTHORITY_MODE: str = "READ_ONLY_ADVISORY"

from .collectors import (
    ModbusTCPClient,
    RedfishHTTPClient,
    SILModbusTCPServer,
    render_prometheus_metrics,
)
from .manifold import ManifoldResult, ManifoldSpec, solve_multirack_manifold
from .physics import (
    CoolantProps,
    FluidType,
    MicrochannelGeometry,
    RackModelSpec,
    SteadyStateResult,
    TransientResult,
    coolant_properties,
    microchannel_cht_solve,
    simulate_pump_trip_transient,
    solve_rack_steady_state,
)
from .pod_mpc import (
    PodHorizonStep,
    PodMPCPlan,
    PodMPCStepDecision,
    optimize_pod_mpc,
)
from .provenance import CONSTANT_REGISTRY, ConstantSpec, report_savings_range
from .psychrometrics import dew_point_c, min_safe_supply_temp_c, wet_bulb_approx_c
from .transient_burst import (
    BurstSegment,
    BurstTransientResult,
    preset_burst_profile,
    simulate_ai_burst,
)
from .validation import (
    IngestionReport,
    MissingChannelError,
    REQUIRED_TELEMETRY_CHANNELS,
    TelemetryValidationError,
    validate_calibration_dataset,
    validate_live_sample,
)

__all__ = [
    "__version__",
    "PHYSICAL_FACILITY_VALIDATED",
    "DEFAULT_AUTHORITY_MODE",
    "ModbusTCPClient",
    "RedfishHTTPClient",
    "SILModbusTCPServer",
    "render_prometheus_metrics",
    "CONSTANT_REGISTRY",
    "ConstantSpec",
    "report_savings_range",
    "dew_point_c",
    "min_safe_supply_temp_c",
    "wet_bulb_approx_c",
    "ManifoldSpec",
    "ManifoldResult",
    "solve_multirack_manifold",
    "PodHorizonStep",
    "PodMPCStepDecision",
    "PodMPCPlan",
    "optimize_pod_mpc",
    "BurstSegment",
    "BurstTransientResult",
    "preset_burst_profile",
    "simulate_ai_burst",
    "CoolantProps",
    "FluidType",
    "MicrochannelGeometry",
    "RackModelSpec",
    "SteadyStateResult",
    "TransientResult",
    "coolant_properties",
    "microchannel_cht_solve",
    "simulate_pump_trip_transient",
    "solve_rack_steady_state",
    "IngestionReport",
    "MissingChannelError",
    "REQUIRED_TELEMETRY_CHANNELS",
    "TelemetryValidationError",
    "validate_calibration_dataset",
    "validate_live_sample",
]

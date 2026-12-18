"""Periastra CoolOps v0.9.0 — Stage 1–6 Software, Protocols, Shadow Daemon & Pillars A–E Engine.

Pre-hardware, zero-dependency liquid-cooling thermal twin, strict telemetry
validator, read-only Modbus-TCP & Redfish protocol adapters, multi-channel
fault diagnosis engine, calibrated conformal safety gate, slew/dew-point-bounded
optimizer, cryptographic OT write path, OpenFOAM case generator + 2D FVM CHT,
closed-loop PI baseline, Stage 3–5 validation harnesses, and Pillar E federated
fleet adaptation.

Honesty invariants (Non-Negotiable Guidelines #1–#19):
- PHYSICAL_FACILITY_VALIDATED is strictly False until Stage 3 hardware & live
  site telemetry validation gates pass and are signed off externally.
- DEFAULT_AUTHORITY_MODE is strictly READ_ONLY_ADVISORY.
"""

from __future__ import annotations

__version__ = "0.9.0"
PHYSICAL_FACILITY_VALIDATED: bool = False
DEFAULT_AUTHORITY_MODE: str = "READ_ONLY_ADVISORY"

from .provenance import CONSTANT_REGISTRY, ConstantSpec, report_savings_range
from .psychrometrics import dew_point_c, min_safe_supply_temp_c, wet_bulb_approx_c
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
    "CONSTANT_REGISTRY",
    "ConstantSpec",
    "report_savings_range",
    "dew_point_c",
    "min_safe_supply_temp_c",
    "wet_bulb_approx_c",
    "ManifoldSpec",
    "ManifoldResult",
    "solve_multirack_manifold",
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

"""Read-only Modbus-TCP (FC03/FC04) and DMTF Redfish telemetry adapters (Stage 3 shadow-ready).

Strictly enforces `READ_ONLY_ADVISORY` at the protocol layer:
- Only Modbus function codes FC03 (Read Holding Registers) and FC04 (Read Input Registers)
  are permitted in read-only mode. Write function codes (FC05/06/15/16/22/23) raise
  `ReadOnlyProtocolViolation` unconditionally unless explicitly authorized through
  `ot_security.SupervisoryWriteController`.
- Every decoded register block or Redfish JSON document passes through
  `validation.validate_live_sample()` with zero silent defaults so unit errors
  (°F, bar, Pa, W vs kW) and missing sensors fail loudly at the OT ingestion boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct
from typing import Any, Mapping, Sequence

from .validation import TelemetryValidationError, validate_live_sample


ALLOWED_READ_FC = (3, 4)
FORBIDDEN_WRITE_FC = (5, 6, 15, 16, 22, 23)


class ReadOnlyProtocolViolation(PermissionError):
    """Raised whenever a write function code is attempted on a read-only protocol adapter."""


class ModbusProtocolError(ValueError):
    """Raised on malformed MBAP headers, Modbus exception frames, or register-map mismatch."""


@dataclass(frozen=True)
class RegisterChannelSpec:
    channel: str
    offset: int  # 0-based offset relative to start_address
    dtype: str = "float32_be"  # "float32_be" | "float32_swapped" | "int16" | "uint16"
    scale: float = 1.0
    bias: float = 0.0


DEFAULT_CDU_REGISTER_MAP: tuple[RegisterChannelSpec, ...] = (
    RegisterChannelSpec("t_sup_c", 0, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("t_out_c", 2, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("flow_lpm", 4, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("dp_kpa", 6, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("t_j_c", 8, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("t_hbm_c", 10, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("p_it_kw", 12, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("t_amb_c", 14, "float32_be", 1.0, 0.0),
    RegisterChannelSpec("rh_pct", 16, "float32_be", 1.0, 0.0),
)


def build_modbus_read_request(
    transaction_id: int,
    unit_id: int,
    function_code: int,
    start_address: int,
    quantity: int,
    authority_mode: str = "READ_ONLY_ADVISORY",
) -> bytes:
    """Build a 12-byte Modbus-TCP MBAP+PDU read frame (FC03/FC04 only in read-only mode)."""
    if function_code in FORBIDDEN_WRITE_FC or (
        authority_mode == "READ_ONLY_ADVISORY" and function_code not in ALLOWED_READ_FC
    ):
        raise ReadOnlyProtocolViolation(
            f"Modbus FC{function_code:02d} blocked under authority_mode={authority_mode}"
        )
    if function_code not in ALLOWED_READ_FC:
        raise ModbusProtocolError(f"Unsupported read function code: {function_code}")
    if not (0 <= transaction_id <= 0xFFFF):
        raise ModbusProtocolError(f"transaction_id out of uint16 range: {transaction_id}")
    if not (0 <= unit_id <= 0xFF):
        raise ModbusProtocolError(f"unit_id out of uint8 range: {unit_id}")
    if not (0 <= start_address <= 0xFFFF):
        raise ModbusProtocolError(f"start_address out of uint16 range: {start_address}")
    if not (1 <= quantity <= 125):
        raise ModbusProtocolError(f"quantity must be in [1, 125]: {quantity}")

    # MBAP: tx_id (2B), protocol_id=0 (2B), length=6 (2B), unit_id (1B)
    # PDU:  fc (1B), start_address (2B), quantity (2B)
    return struct.pack(">HHHBBHH", transaction_id, 0, 6, unit_id, function_code, start_address, quantity)


def encode_sil_modbus_read_response(
    transaction_id: int,
    unit_id: int,
    function_code: int,
    registers: Sequence[int],
) -> bytes:
    """Encode a valid Modbus-TCP FC03/FC04 response frame for software-in-the-loop (SIL) tests."""
    if function_code not in ALLOWED_READ_FC:
        raise ModbusProtocolError(f"Only FC03/FC04 responses supported: {function_code}")
    byte_count = 2 * len(registers)
    if byte_count > 250:
        raise ModbusProtocolError("Modbus response exceeds 250 payload bytes")
    pdu = struct.pack(">BB", function_code, byte_count) + struct.pack(f">{len(registers)}H", *registers)
    mbap = struct.pack(">HHHB", transaction_id, 0, len(pdu) + 1, unit_id)
    return mbap + pdu


def decode_modbus_read_response(
    frame: bytes,
    expected_tx_id: int,
    expected_unit_id: int,
    expected_fc: int,
) -> list[int]:
    """Validate MBAP + PDU header and return unpacked 16-bit big-endian register words."""
    if len(frame) < 9:
        raise ModbusProtocolError(f"Frame too short ({len(frame)} bytes)")
    tx_id, proto_id, length, unit_id = struct.unpack(">HHHB", frame[:7])
    if proto_id != 0:
        raise ModbusProtocolError(f"Non-zero Modbus protocol_id: {proto_id}")
    if tx_id != expected_tx_id:
        raise ModbusProtocolError(f"Transaction ID mismatch: got {tx_id}, expected {expected_tx_id}")
    if unit_id != expected_unit_id:
        raise ModbusProtocolError(f"Unit ID mismatch: got {unit_id}, expected {expected_unit_id}")
    if len(frame) != 6 + length:
        raise ModbusProtocolError(f"MBAP length mismatch: header declares {length}, frame has {len(frame) - 6}")

    fc = frame[7]
    if fc & 0x80:
        exc_code = frame[8]
        raise ModbusProtocolError(f"Modbus exception response: fc=0x{fc:02X}, code=0x{exc_code:02X}")
    if fc != expected_fc:
        raise ModbusProtocolError(f"Function code mismatch: got {fc}, expected {expected_fc}")

    byte_count = frame[8]
    if byte_count % 2 != 0 or len(frame) != 9 + byte_count:
        raise ModbusProtocolError(f"Invalid register payload byte_count={byte_count} for frame len={len(frame)}")

    n_regs = byte_count // 2
    return list(struct.unpack(f">{n_regs}H", frame[9:]))


def encode_sample_to_registers(
    sample: Mapping[str, float],
    register_map: Sequence[RegisterChannelSpec] = DEFAULT_CDU_REGISTER_MAP,
) -> list[int]:
    """Pack a telemetry sample into 16-bit Modbus registers for SIL protocol testing."""
    max_reg = 0
    for spec in register_map:
        span = 2 if spec.dtype.startswith("float32") else 1
        max_reg = max(max_reg, spec.offset + span)
    regs = [0] * max_reg
    for spec in register_map:
        raw_val = (float(sample[spec.channel]) - spec.bias) / spec.scale
        if spec.dtype == "float32_be":
            w_hi, w_lo = struct.unpack(">HH", struct.pack(">f", raw_val))
            regs[spec.offset] = w_hi
            regs[spec.offset + 1] = w_lo
        elif spec.dtype == "float32_swapped":
            w_hi, w_lo = struct.unpack(">HH", struct.pack(">f", raw_val))
            regs[spec.offset] = w_lo
            regs[spec.offset + 1] = w_hi
        elif spec.dtype == "int16":
            regs[spec.offset] = struct.unpack(">H", struct.pack(">h", int(round(raw_val))))[0]
        elif spec.dtype == "uint16":
            regs[spec.offset] = int(round(raw_val)) & 0xFFFF
        else:
            raise ModbusProtocolError(f"Unknown dtype: {spec.dtype}")
    return regs


def decode_registers_to_sample(
    registers: Sequence[int],
    timestamp: float,
    register_map: Sequence[RegisterChannelSpec] = DEFAULT_CDU_REGISTER_MAP,
    validate: bool = True,
    check_energy_balance: bool = True,
) -> dict[str, float]:
    """Decode raw 16-bit Modbus registers into a validated CoolOps telemetry dictionary."""
    decoded: dict[str, float] = {"timestamp": float(timestamp)}
    for spec in register_map:
        span = 2 if spec.dtype.startswith("float32") else 1
        if spec.offset + span > len(registers):
            raise ModbusProtocolError(
                f"Register buffer too short for channel '{spec.channel}' at offset {spec.offset}"
            )
        if spec.dtype == "float32_be":
            raw_bytes = struct.pack(">HH", registers[spec.offset], registers[spec.offset + 1])
            val = struct.unpack(">f", raw_bytes)[0]
        elif spec.dtype == "float32_swapped":
            raw_bytes = struct.pack(">HH", registers[spec.offset + 1], registers[spec.offset])
            val = struct.unpack(">f", raw_bytes)[0]
        elif spec.dtype == "int16":
            val = float(struct.unpack(">h", struct.pack(">H", registers[spec.offset]))[0])
        elif spec.dtype == "uint16":
            val = float(registers[spec.offset] & 0xFFFF)
        else:
            raise ModbusProtocolError(f"Unknown register dtype: {spec.dtype}")
        decoded[spec.channel] = val * spec.scale + spec.bias

    if validate:
        return validate_live_sample(decoded, check_energy_balance=check_energy_balance)
    return decoded


def extract_redfish_telemetry(
    payload: Mapping[str, Any],
    timestamp: float,
    validate: bool = True,
    check_energy_balance: bool = True,
) -> dict[str, float]:
    """Extract canonical CoolOps telemetry from a DMTF Redfish Thermal/Power JSON snapshot.

    Expected read-only schema (supports nested `LiquidCooling`, `PowerSubsystem`, `Environment`):
    - `LiquidCooling`: `SupplyTemperatureCelsius`, `ReturnTemperatureCelsius`,
      `FlowRateLitersPerMinute`, `DifferentialPressurekPa`
    - `Thermal`: `MaxGpuJunctionCelsius`, `MaxHbmCelsius`
    - `Power`: `TotalRackPowerWatts` (explicitly converted W -> kW) OR `TotalRackPowerkW`
    - `Environment`: `AmbientTemperatureCelsius`, `RelativeHumidityPercent`
    """
    if not isinstance(payload, Mapping):
        raise TelemetryValidationError("redfish_payload", "expected_json_object", type(payload).__name__)

    lc = payload.get("LiquidCooling") if isinstance(payload.get("LiquidCooling"), Mapping) else {}
    th = payload.get("Thermal") if isinstance(payload.get("Thermal"), Mapping) else {}
    pw = payload.get("Power") if isinstance(payload.get("Power"), Mapping) else {}
    env = payload.get("Environment") if isinstance(payload.get("Environment"), Mapping) else {}

    # Reject explicit non-SI unit tags loudly if present
    temp_unit = str(lc.get("TemperatureUnit", "C")).strip().upper()
    if temp_unit not in ("C", "CELSIUS", "DEGC"):
        raise TelemetryValidationError("t_sup_c", f"non_celsius_redfish_unit:{temp_unit}", temp_unit)
    press_unit = str(lc.get("PressureUnit", "kPa")).strip().lower()
    if press_unit not in ("kpa",):
        raise TelemetryValidationError("dp_kpa", f"non_kpa_redfish_unit:{press_unit}", press_unit)

    p_it_kw: Any = None
    if "TotalRackPowerkW" in pw and pw["TotalRackPowerkW"] is not None:
        p_it_kw = pw["TotalRackPowerkW"]
    elif "TotalRackPowerWatts" in pw and pw["TotalRackPowerWatts"] is not None:
        raw_w = float(pw["TotalRackPowerWatts"])
        if not math.isfinite(raw_w):
            raise TelemetryValidationError("p_it_kw", "non_finite_watts", raw_w)
        p_it_kw = raw_w / 1000.0

    sample: dict[str, Any] = {"timestamp": float(timestamp)}
    mapping_pairs = [
        ("t_sup_c", lc.get("SupplyTemperatureCelsius")),
        ("t_out_c", lc.get("ReturnTemperatureCelsius")),
        ("flow_lpm", lc.get("FlowRateLitersPerMinute")),
        ("dp_kpa", lc.get("DifferentialPressurekPa")),
        ("t_j_c", th.get("MaxGpuJunctionCelsius")),
        ("t_hbm_c", th.get("MaxHbmCelsius")),
        ("p_it_kw", p_it_kw),
        ("t_amb_c", env.get("AmbientTemperatureCelsius")),
        ("rh_pct", env.get("RelativeHumidityPercent")),
    ]
    for ch, val in mapping_pairs:
        if val is not None:
            sample[ch] = val

    if validate:
        return validate_live_sample(sample, check_energy_balance=check_energy_balance)
    return {k: float(v) for k, v in sample.items()}

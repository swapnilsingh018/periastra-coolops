"""Live wire telemetry collectors, loopback SIL Modbus-TCP CDU server & Prometheus metrics.

Zero-dependency pure-Python stdlib networking:
1. `ModbusTCPClient`: live TCP socket reader enforcing FC03/FC04 read-only mode,
   MBAP framing validation, and strict `validate_live_sample()` ingestion.
2. `RedfishHTTPClient`: read-only HTTP/HTTPS JSON poller for DMTF Redfish endpoints
   enforcing scheme allowlist, payload size cap, and SI unit validation.
3. `SILModbusTCPServer`: deterministic physics-backed loopback Modbus-TCP CDU emulator
   for offline software-in-the-loop (SIL) testing and operator demos.
4. `render_prometheus_metrics`: OpenMetrics/Prometheus text exposition formatter.
"""

from __future__ import annotations

import json
import math
import re
import socket
import socketserver
import ssl
import struct
import threading
import time
from typing import Any, Mapping, Sequence
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from .physics import RackModelSpec, solve_rack_steady_state
from .protocols import (
    ALLOWED_READ_FC,
    DEFAULT_CDU_REGISTER_MAP,
    FORBIDDEN_WRITE_FC,
    ModbusProtocolError,
    ReadOnlyProtocolViolation,
    RegisterChannelSpec,
    build_modbus_read_request,
    decode_modbus_read_response,
    decode_registers_to_sample,
    encode_sample_to_registers,
    encode_sil_modbus_read_response,
    extract_redfish_telemetry,
)


def _recv_exact(sock: socket.socket, n_bytes: int) -> bytes:
    chunks: list[bytes] = []
    remaining = int(n_bytes)
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ModbusProtocolError(f"Unexpected EOF reading Modbus frame ({remaining} bytes remaining)")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


class ModbusTCPClient:
    """Live TCP Modbus-TCP read-only poller (FC03/FC04 strictly)."""

    def __init__(
        self,
        host: str,
        port: int = 502,
        unit_id: int = 1,
        timeout_s: float = 3.0,
        authority_mode: str = "READ_ONLY_ADVISORY",
    ) -> None:
        if not host:
            raise ValueError("host cannot be empty")
        self.host = str(host)
        self.port = int(port)
        self.unit_id = int(unit_id)
        self.timeout_s = float(timeout_s)
        self.authority_mode = str(authority_mode)
        self._tx_counter = 1

    def read_registers(
        self,
        start_address: int = 0,
        quantity: int = 18,
        function_code: int = 3,
    ) -> list[int]:
        tx_id = self._tx_counter & 0xFFFF
        self._tx_counter = (self._tx_counter + 1) % 65535 or 1
        req = build_modbus_read_request(
            transaction_id=tx_id,
            unit_id=self.unit_id,
            function_code=function_code,
            start_address=start_address,
            quantity=quantity,
            authority_mode=self.authority_mode,
        )
        with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
            sock.settimeout(self.timeout_s)
            sock.sendall(req)
            mbap = _recv_exact(sock, 7)
            _rx_tx, _proto, length, _uid = struct.unpack(">HHHB", mbap)
            if length < 2 or length > 260:
                raise ModbusProtocolError(f"Implausible Modbus MBAP length: {length}")
            pdu = _recv_exact(sock, length - 1)
        return decode_modbus_read_response(mbap + pdu, tx_id, self.unit_id, function_code)

    def poll_sample(
        self,
        timestamp: float | None = None,
        start_address: int = 0,
        quantity: int = 18,
        function_code: int = 3,
        register_map: Sequence[RegisterChannelSpec] = DEFAULT_CDU_REGISTER_MAP,
        validate: bool = True,
    ) -> dict[str, float]:
        regs = self.read_registers(
            start_address=start_address,
            quantity=quantity,
            function_code=function_code,
        )
        ts = float(timestamp) if timestamp is not None else time.time()
        return decode_registers_to_sample(
            regs,
            timestamp=ts,
            register_map=register_map,
            validate=validate,
            check_energy_balance=True,
        )


class RedfishHTTPClient:
    """Read-only HTTP/HTTPS client for DMTF Redfish Thermal/LiquidCooling telemetry."""

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        timeout_s: float = 3.0,
        max_bytes: int = 524_288,
        verify_tls: bool = True,
    ) -> None:
        parsed = urllib_parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Redfish base_url must be http(s)://host[:port]: got {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_s = float(timeout_s)
        self.max_bytes = int(max_bytes)
        self.verify_tls = bool(verify_tls)

    def poll_sample(
        self,
        path: str = "/redfish/v1/Chassis/Rack1/Thermal",
        timestamp: float | None = None,
        validate: bool = True,
    ) -> dict[str, float]:
        rel = "/" + path.lstrip("/")
        url = self.base_url + rel
        headers = {"Accept": "application/json", "User-Agent": "periastra-coolops/1.0"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib_request.Request(url, headers=headers, method="GET")
        ctx = None
        if url.startswith("https://") and not self.verify_tls:
            ctx = ssl._create_unverified_context()
        with urllib_request.urlopen(req, timeout=self.timeout_s, context=ctx) as resp:
            raw = resp.read(self.max_bytes + 1)
            if len(raw) > self.max_bytes:
                raise ValueError(f"Redfish response exceeded max_bytes={self.max_bytes}")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Redfish response must be a JSON object, got {type(payload).__name__}")
        ts = float(timestamp) if timestamp is not None else time.time()
        return extract_redfish_telemetry(payload, timestamp=ts, validate=validate, check_energy_balance=True)


class _SILModbusHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        srv: SILModbusTCPServer = self.server  # type: ignore[assignment]
        self.request.settimeout(2.0)
        try:
            while True:
                try:
                    mbap = _recv_exact(self.request, 7)
                except (ModbusProtocolError, TimeoutError, OSError):
                    return
                tx_id, proto_id, length, unit_id = struct.unpack(">HHHB", mbap)
                if proto_id != 0 or length < 2 or length > 260:
                    return
                try:
                    pdu = _recv_exact(self.request, length - 1)
                except (ModbusProtocolError, TimeoutError, OSError):
                    return
                fc = pdu[0]
                if fc in FORBIDDEN_WRITE_FC or fc not in ALLOWED_READ_FC or len(pdu) < 5:
                    # Modbus Exception 0x01: Illegal Function (hardware-level read-only safety)
                    exc_pdu = struct.pack(">BB", (fc | 0x80) & 0xFF, 0x01)
                    resp = struct.pack(">HHHB", tx_id, 0, len(exc_pdu) + 1, unit_id) + exc_pdu
                    self.request.sendall(resp)
                    continue
                start_addr, qty = struct.unpack(">HH", pdu[1:5])
                regs = srv.snapshot_registers()
                if start_addr + qty > len(regs):
                    exc_pdu = struct.pack(">BB", (fc | 0x80) & 0xFF, 0x02)
                    resp = struct.pack(">HHHB", tx_id, 0, len(exc_pdu) + 1, unit_id) + exc_pdu
                    self.request.sendall(resp)
                    continue
                slice_regs = regs[start_addr : start_addr + qty]
                resp = encode_sil_modbus_read_response(tx_id, unit_id, fc, slice_regs)
                self.request.sendall(resp)
        except Exception:
            return


class SILModbusTCPServer(socketserver.ThreadingTCPServer):
    """Physics-backed loopback Modbus-TCP CDU simulator for SIL verification."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int] = ("127.0.0.1", 0),
        spec: RackModelSpec | None = None,
        register_map: Sequence[RegisterChannelSpec] = DEFAULT_CDU_REGISTER_MAP,
    ) -> None:
        self.spec = spec or RackModelSpec()
        self.register_map = tuple(register_map)
        self._lock = threading.RLock()
        self._state = {
            "t_sup_c": 24.0,
            "flow_frac": 1.0,
            "fouling": 0.05,
            "t_amb_c": 26.0,
            "rh_pct": 48.0,
            "load_frac": 1.0,
            "dp_override_kpa": None,
        }
        self._thread: threading.Thread | None = None
        super().__init__(server_address, _SILModbusHandler)

    def set_operating_point(
        self,
        *,
        t_sup_c: float | None = None,
        flow_frac: float | None = None,
        fouling: float | None = None,
        t_amb_c: float | None = None,
        rh_pct: float | None = None,
        load_frac: float | None = None,
        dp_override_kpa: float | None = None,
    ) -> None:
        with self._lock:
            if t_sup_c is not None:
                self._state["t_sup_c"] = float(t_sup_c)
            if flow_frac is not None:
                self._state["flow_frac"] = float(flow_frac)
            if fouling is not None:
                self._state["fouling"] = float(fouling)
            if t_amb_c is not None:
                self._state["t_amb_c"] = float(t_amb_c)
            if rh_pct is not None:
                self._state["rh_pct"] = float(rh_pct)
            if load_frac is not None:
                self._state["load_frac"] = float(load_frac)
            self._state["dp_override_kpa"] = dp_override_kpa

    def snapshot_registers(self) -> list[int]:
        with self._lock:
            st = dict(self._state)
        ss = solve_rack_steady_state(
            self.spec,
            t_sup_c=float(st["t_sup_c"]),
            flow_frac=float(st["flow_frac"]),
            fouling=float(st["fouling"]),
            t_amb_c=float(st["t_amb_c"]),
            load_frac=float(st["load_frac"]),
        )
        dp_kpa = float(st["dp_override_kpa"]) if st["dp_override_kpa"] is not None else ss.dp_kpa
        sample = {
            "t_sup_c": ss.t_sup_c,
            "t_out_c": ss.t_out_c,
            "flow_lpm": self.spec.nom_flow_lpm * float(st["flow_frac"]),
            "dp_kpa": dp_kpa,
            "t_j_c": ss.t_j_c,
            "t_hbm_c": ss.t_hbm_c,
            "p_it_kw": ss.q_total_kw,
            "t_amb_c": float(st["t_amb_c"]),
            "rh_pct": float(st["rh_pct"]),
        }
        return encode_sample_to_registers(sample, register_map=self.register_map)

    def start_background(self) -> int:
        if self._thread is None:
            self._thread = threading.Thread(target=self.serve_forever, daemon=True)
            self._thread.start()
        return int(self.server_address[1])

    def stop_background(self) -> None:
        self.shutdown()
        self.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


_PROM_METRIC_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")


def _escape_prom_label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus_metrics(
    *,
    version: str,
    authority_mode: str,
    physical_facility_validated: bool,
    request_counts: Mapping[str, int],
    gauges: Mapping[str, float],
) -> str:
    """Format CoolOps runtime telemetry in Prometheus 0.0.4 text exposition syntax."""
    p_val = "true" if physical_facility_validated else "false"
    v_esc = _escape_prom_label(version)
    a_esc = _escape_prom_label(authority_mode)
    lines: list[str] = [
        "# HELP coolops_info Periastra CoolOps runtime metadata and validation scope",
        "# TYPE coolops_info gauge",
        f'coolops_info{{version="{v_esc}",authority_mode="{a_esc}",physical_facility_validated="{p_val}"}} 1',
        "# HELP coolops_api_requests_total Total authenticated/handled API requests by route",
        "# TYPE coolops_api_requests_total counter",
    ]
    for route in sorted(request_counts.keys()):
        r_esc = _escape_prom_label(route)
        lines.append(f'coolops_api_requests_total{{route="{r_esc}"}} {int(request_counts[route])}')

    for name in sorted(gauges.keys()):
        if not _PROM_METRIC_RE.match(name):
            raise ValueError(f"Invalid Prometheus metric name: {name!r}")
        val = float(gauges[name])
        if not math.isfinite(val):
            continue
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {val:.6g}")

    return "\n".join(lines) + "\n"

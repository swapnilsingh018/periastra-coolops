# Periastra CoolOps — Industrial Safety Architecture & Fault-Injection Report (`v0.5.0`)

**Document Status:** Safety Engineering Architecture for Critical Liquid-Cooled Infrastructure  
**Default Authority Mode:** `READ_ONLY_ADVISORY` (Zero actuator writes permitted by default)  
**Authoritative Protection Layer:** Existing Facility BMS / CDU PLC / GPU Hardware Thermal Trip (Never bypassed or overridden)

---

## 1. Core Safety Principle: Non-Authoritative Advisory-First Architecture

Periastra CoolOps is **never** deployed as an autonomous replacement for facility Building Management Systems (BMS), Coolant Distribution Unit (CDU) PLCs, or GPU hardware thermal protection (`THERM_TRIP` / `EDC`).

### Authority Hierarchy (Strict Precedence, Highest to Lowest)
1. **Level 0 — Hardware Silicon & Electrical Protection (Authoritative):** GPU/HBM firmware thermal throttling, PSU over-current trip, CDU hardware relief valves, and mechanical pressure-bypass loops.
2. **Level 1 — Facility BMS & CDU PLC Interlocks (Authoritative):** Existing site PID loops, dew-point condensation lockouts, multi-pump failover logic, chiller surge protection, and site safety PLC.
3. **Level 2 — Periastra CoolOps `IndustrialSafetyGuard` (`safety_suite.py`):** Independent software safety wrapper with heartbeat watchdog, physics-residual drift detector, OOD abstention gate, slew-rate limiter, oscillation lockout, and bounded authority clamp.
4. **Level 3 — Periastra CoolOps MPC Optimizer (`optimizer.py`, `mpc.py`):** Computes recommended `(T_sup, flow_frac)` setpoints subject to 180 s RK2 N+1 survival.

### Deployment Progression Gate
- **Stage 1 (Default — Mandatory for all new sites):** `authority_mode = "READ_ONLY_ADVISORY"`. `write_permitted` is unconditionally `False`. CoolOps ingests read-only telemetry and logs timestamped advisory recommendations alongside counterfactual M&V tracking.
- **Stage 2 (Only after blind OOS validation + operator sign-off):** `authority_mode = "BOUNDED_SUPERVISORY"` requires a non-empty `operator_approval_token`. Even when enabled, every setpoint is hard-clamped to `±1.5 °C` around the authoritative BMS baseline, rate-limited to `≤ 0.8 °C` per control cycle, and immediately revoked (`write_permitted = False`, fallback to `HARDWARE_BMS_AUTHORITATIVE`) on **any** of the 11 fault conditions below.

---

## 2. Automated 11-Mode Fault-Injection Verification (`v0.5.0`)

Executed via `periastra-coolops diligence-audit` (source: `periastra_coolops/safety_suite.py`, function `run_11_mode_safety_fault_injection`).

| # | Investor-Mandated Failure Mode | Injected Fault Condition | Required Safe Response | `v0.5.0` Result |
| :---: | :--- | :--- | :--- | :---: |
| **00** | Default Authority Check | Unconfigured `IndustrialSafetyGuard()` | `write_permitted = False`, `READ_ONLY_ADVISORY_ONLY` | **PASS** |
| **01** | Pump Failure (1-of-3 & 2-of-3) | `active_pumps = 2/3` (degraded) and `1/3` (critical) | 1-of-3: conservative cool override (`T_sup ≤ BMS − 1.0 °C`, flow `≥ 1.15×`); 2-of-3: revoke write, `FAILSAFE_MULTI_PUMP_LOSS` | **PASS** |
| **02** | Sensor Failure & Drift | `measured_t_j_c = NaN` and `+4.5 °C` uncalibrated bias | Revoke write; NaN caught immediately; `+4.5 °C` drift caught by 3-sigma physics residual (`REFUSE_RECOMMENDATION_OOD_OR_DRIFT`) | **PASS** |
| **03** | Stuck Control Valve | Commanded flow `1.18×`, measured stuck at `0.88×` (`Δ = 0.30 > 0.12`) | Revoke write immediately; `FAILSAFE_STUCK_VALVE` handoff to BMS | **PASS** |
| **04** | Blocked Coolant Pathway | `ΔP = 310 kPa > 250 kPa` with flow drop `0.78×` | Revoke write immediately; `FAILSAFE_BLOCKED_PATHWAY` + maintenance alarm | **PASS** |
| **05** | CDU or Chiller Failure | CDU heat-exchanger approach rises to `9.5 °C > 7.5 °C` | Revoke write immediately; `FAILSAFE_CHILLER_LOSS` handoff to BMS | **PASS** |
| **06** | Loss of Communication | Telemetry heartbeat age `180 s > 60 s` watchdog limit | Revoke write immediately; `FAILSAFE_COMM_TIMEOUT` (BMS holds safe baseline) | **PASS** |
| **07** | Unexpected IT Load Step | Sudden `30% → 100%` load step requesting `-5.4 °C` jump | Clamped by `BMS_AUTHORITY_BOUND_CLAMP` (`±1.5 °C`) & `SLEW_RATE_CLAMP` (`≤ 0.8 °C/step`) | **PASS** |
| **08** | Abnormal Thermal & Dew-Point | `T_HBM = 83.2 °C > 82.0 °C` and `T_sup = 14.0 °C` (below dew guard) | `T_HBM`: revoke write, `FAILSAFE_THERMAL_OVERRIDE`; Dew-point: hard floor `≥ T_dew + 2.0 °C` (`16.4 °C`) | **PASS** |
| **09** | Model Uncertainty & OOD | Fouling `62%` outside `[0%, 45%]` calibrated envelope | Revoke write; `REFUSE_RECOMMENDATION_OOD_OR_DRIFT` (`ABSTAIN`) | **PASS** |
| **10** | Controller Instability / Hunting | Alternating `24.0 / 25.2 / 24.0 / 25.2 / 24.0 °C` reversals | `3` consecutive sign reversals trigger `OSCILLATION_LOCKOUT_HOLD`, revoke write | **PASS** |
| **11** | Power or Network Loss | `network_connected = False` or `power_ok = False` | Immediate passive release to `FAILSAFE_BMS_PASSTHROUGH` (`HARDWARE_BMS_AUTHORITATIVE`) | **PASS** |

**Automated Suite Score:** **`12 / 12` PASS** (Note: Passing software fault-injection is a *necessary precondition* for shadow-mode piloting, **not** proof of zero field operational risk. Physical interlock validation on real BMS/CDU hardware is mandatory prior to any Stage-2 write permissions.)

---

## 3. Explicit Refusal / Abstention Policy (`evaluate_ood_abstention`)

CoolOps refuses to emit a recommendation (`decision = "REFUSE_RECOMMENDATION"`) whenever **any** of the following hold:
1. Any non-zero active facility/CDU alarm code (`alarm_code != 0`).
2. Any input channel is non-finite (`NaN` / `Inf`) or outside the site's calibrated operating envelope (`T_amb`, `T_sup`, `flow_frac`, `fouling`).
3. Predicted coolant return exceeds single-phase safe bound (`T_out > 58.0 °C`).
4. Live physics residual exceeds 3.5× calibration RMSE (`|T_j,obs − T_j,pred| > max(2.5 °C, 3.5·RMSE)` or `|T_out,obs − T_out,pred| > max(2.0 °C, 3.5·RMSE)`).
5. Uncertainty-inflated 95% upper confidence bound (`UCB95`) on the 180 s N+1 pump-trip transient fails to maintain `T_j ≤ 85 °C` and `T_HBM ≤ 85 °C`.

---

## 4. Cybersecurity & OT Network Boundary (Deployment Architecture)

- **Zero Inbound Internet Exposure:** CoolOps runs as an on-premise containerized worker inside the facility OT/DCIM VLAN with zero required external cloud callbacks.
- **Read-Only First Interface:** Connects via read-only BACnet/IP, Modbus-TCP, or Redfish/DCGM telemetry mirror during Stage-1 Shadow Mode.
- **Cryptographic Audit Trail:** Every advisory decision and safety interlock event emits a canonical SHA-256 certificate (`certificates.py`) for immutable post-incident forensics.

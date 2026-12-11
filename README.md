# Periastra CoolOps

**Physics-Exact AI Data-Center Liquid-Cooling (PG25/Water), Bellman MPC, Telemetry Calibration, Fleet Straggler Prevention & Redfish Safety Engine**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-d49b54.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20float64)-57bfa1.svg)](#install)
[![Validation: 10/10 Pillars](https://img.shields.io/badge/Validation-10%2F10%20Published%20Standards-57bfa1.svg)](#10-pillar-published-standard-validation)
[![Live Control Room](https://img.shields.io/badge/Live%20Control%20Room-swapnilsingh.co.in%2Fcoolops.html-f4be57.svg)](https://www.swapnilsingh.co.in/coolops.html)

**Periastra CoolOps** solves the coupled silicon-leakage, HBM4 thermal-refresh, PG25 hydraulic, and grid-TOU control problem for 120–180 kW direct-liquid-cooled (DLC) AI campuses. Conventional DCIM controllers either over-chill primary loops at static `22 °C` (burning `$1.5M–$5.6M/yr` in avoidable chiller and tower water expense per 400-rack campus) or raise supply temperature for lower PUE without enforcing 180-second N+1 CDU pump-trip survival, dew-point condensation margin, or per-CDU cold-plate fouling heterogeneity — causing GPU thermal throttling (`-23%` to `-75%` MFU) and synchronous all-reduce cluster stragglers.

Periastra CoolOps jointly optimizes `(T_sup, flow, power_cap, TES_dispatch)` for minimum **`$/Effective-PFLOP-hr`** using exact `float64` ASHRAE PG25/IAPWS-95 thermophysics, 24-hour receding-horizon Bellman Dynamic Programming MPC, Gauss–Newton BMS telemetry calibration, fail-closed DMTF Redfish/Modbus supervisory interlocks, and hash-chained SHA-256 operational audit certificates.

**[Live Interactive AI Data-Center Control Room](https://www.swapnilsingh.co.in/coolops.html)** · **[Sample Boardroom CFO Audit Report](examples/gb200_ercot_executive_audit.html)**

---

## 10-Pillar Published-Standard Validation (`v0.2.0`)

Reproduced in `0.634 s` via `periastra-coolops validate --out validation_report.json` (`10 / 10` passed, SHA-256 signed):

| Pillar | Reference Standard / Verification Target | Measured Result |
| :--- | :--- | :--- |
| **01. Fluid Thermophysics** | ASHRAE Fundamentals PG25 (25% propylene glycol) & IAPWS-95 DI water (`20–40 °C`) | Max error: `rho 0.027%`, `cp 0.033%`, `mu 0.241%`, `k 0.923%` |
| **02. Psychrometrics** | ASHRAE Psychrometric Chart Magnus–Tetens dew-point (`T_dew + 2.0 °C` guard) | Max dew-point error: `0.0347 °C` |
| **03. CHT, Hydraulics & Chiller** | Gnielinski (1976) `Nu`, Haaland (1983) `f`, AHRI 550/590 VFD chiller PLR COP | `Nu(10k,6)=77.19`, `f=0.0329`, `COP(55% PLR)=8.20 > COP(100%)=7.69` |
| **04. Hardware Envelope** | NVIDIA GB200 NVL72 / OCP PG25 operating point (`25 °C` supply, `131 LPM`) | `122.2 kW`, `ΔT=13.71 °C`, `T_j=70.38 °C`, `T_hbm=73.13 °C`, `ΔP=160.7 kPa` |
| **05. Conservation Laws** | First-Law enthalpy closure & Gouy–Stodola Second-Law `S_gen > 0` (`24` cases, `4` platforms, `2` coolants) | Max 1st-Law error: `3.94e-16` · Min `S_gen`: `8.74 W/K` |
| **06. Transient ODE** | 180 s Heun RK2 N+1 CDU pump-trip grid refinement (`N=30, 60, 120`) | Convergence `0.112 → 0.038 → 0.011 °C` · Integral closure `6.67e-16` |
| **07. 24-Hour Bellman MPC** | Summer ERCOT peak-demand ratchet shaving + `<= 2.0 °C/hr` thermal slew clamp | `+$3.012/rack/day` over myopic, `0.758 kW/rack` (`303 kW`/campus) shaved, `0` N+1 fails |
| **08. System ID & Shadow Pilot** | Damped Gauss–Newton recovery of hidden fouling (`0.28`) & TIM wear (`0.0022 K/W`) + 48 h read-only replay | Identified `0.2812` (`0.0012` err) & `0.002211 K/W`, `RMSE=0.171 °C`, `$2.89M/yr` annualized savings |
| **09. Fleet Straggler Control** | 400-rack (25-CDU) heterogeneous fouling (`5%–42%`) synchronous all-reduce cluster | Uniform warm: `44.09%` MFU (`$21,275/hr` burn) → Periastra: **`100.0%` MFU (`$0/hr` burn)** |
| **10. Industrial Safety & Ledger** | DMTF Redfish `ThermalEquipment/CDUs`, Modbus `40001–40005`, stale/NaN interlocks, hash-chained SHA-256 | Slew clamp, stale/NaN fail-closed, chain verification & entry-0 tamper catch: **All Passed** |

---

## Global 140,160-Hour Verified Benchmark (400-Rack Enterprise AI Campus, PG25, 15% Fouling)

Measured via `periastra-coolops benchmark --racks 400 --fouling 0.15 --hours 8760` across **4 multi-vendor liquid-cooled GPU platforms × 4 global climate/TOU hubs × 8,760 hourly points (`140,160` coupled PG25 physics-hours, `44.6 s` wall time)**:

| GPU Platform (400 Racks) | Global Hub | Legacy PUE | Periastra PUE | Warm / PUE-ML N+1 Fail Hrs | Periastra N+1 Fail Hrs | Total Econ Savings vs Legacy | 5-Yr NPV (TES Retrofit) | Payback |
| :--- | :--- | ---: | ---: | :---: | :---: | ---: | ---: | ---: |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | ERCOT West Texas | `1.176` | **`1.149`** | `8,760` / `8,760` | **`0`** | **`$2,293,038 / yr`** | `$6.56M` | `13.6 mo` |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | PJM Ashburn VA | `1.154` | **`1.135`** | `8,760` / `8,760` | **`0`** | **`$1,870,237 / yr`** | `$4.87M` | `16.7 mo` |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | EU Frankfurt / Milan | `1.141` | **`1.130`** | `8,760` / `8,760` | **`0`** | **`$2,466,598 / yr`** | `$7.25M` | `12.6 mo` |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | APAC Singapore | `1.250` | **`1.184`** | `8,760` / `8,760` | **`0`** | **`$5,611,119 / yr`** | **`$19.80M`** | **`5.6 mo`** |
| **AMD Instinct MI355X DLC** (`55.8 MW`) | EU Frankfurt / Milan | `1.136` | **`1.143`** | `8,760` / `8,760` | **`0`** | **`$2,374,002 / yr`** | `$6.88M` | `13.1 mo` |
| **AMD Instinct MI355X DLC** (`55.8 MW`) | APAC Singapore | `1.247` | **`1.240`** | `8,760` / `8,760` | **`0`** | **`$2,672,343 / yr`** | `$8.07M` | `11.7 mo` |
| **NVIDIA HGX H200 DLC** (`19.1 MW`) | APAC Singapore | `1.270` | **`1.178`** | `0` / `8,760` | **`0`** | **`$2,726,832 / yr`** | `$8.29M` | `11.4 mo` |
| **Rubin Ultra 180 kW** (`71.4 MW`) | EU Frankfurt / Milan | `1.131` | **`1.131`** | `8,760` / `8,760` | **`0`** | **`$3,652,966 / yr`** | `$11.99M` | `8.5 mo` |
| **Rubin Ultra 180 kW** (`71.4 MW`) | APAC Singapore | `1.246` | **`1.222`** | `8,760` / `8,760` | **`0`** | **`$4,549,763 / yr`** | **`$15.57M`** | **`6.9 mo`** |

- **Mean annual total economic savings vs. Legacy Chilled Water across all 16 configurations:** **`$2,444,575 / yr`** (peak **`$5,611,119 / yr`**; full 16-row matrix in [`global_benchmark_report.json`](global_benchmark_report.json))
- **Cooling-tower evaporative water savings (GB200 ERCOT 400-rack):** **`166,368 m³/yr`** (WUE tracking included alongside `4,243.6 tCO2e/yr` carbon reduction and `84.0%` 5-year IRR)
- **Max First-Law liquid-loop enthalpy error across all `140,160` hours:** **`4.07e-16`**
- **Total N+1 CDU pump-trip failure hours across all `140,160` hours:** **`0.0`** (vs. `105,120` for static ASHRAE warm-water and `140,160` for greedy PUE-only ML)
- **AMD MI355X & Rubin Ultra warm-water protection:** Under 15% PG25 cold-plate fouling, static ASHRAE warm-water degrades AMD MI355X to `52.56%` MFU and Rubin Ultra to `77.02%` MFU; Periastra CoolOps sustains **`100.0%` MFU** and `0` N+1 failures across all 16 campus configurations.

---

## Enterprise Capabilities

1. **ASHRAE PG25 & IAPWS-95 Thermophysics (`thermophysics.py`, `physics.py`):** Temperature-dependent `rho(T), cp(T), mu(T), k(T), Pr(T)`, Haaland friction factor, Gnielinski microchannel convection, AHRI 550/590 part-load VFD chiller COP, evaporative WUE makeup water, Magnus–Tetens dew-point guard (`T_sup >= T_dew + 2.0 °C`), manifold pressure-drop ceiling, and Gouy–Stodola Second-Law entropy generation.
2. **24-Hour Receding-Horizon Bellman MPC (`mpc.py`):** Dynamic Programming optimization over discretized TES state-of-charge bins co-optimizing TOU electricity, monthly peak-demand ratchet charges (`$/kW-mo`), carbon and water costs, thermal slew-rate bounds (`<= 2.0 °C/hr`), dew-point safety, and 180 s N+1 pump-trip survival.
3. **Zero-Risk Read-Only Shadow-Mode Pilot & System ID (`calibration.py`):** Ingests BMS CSV telemetry and EnergyPlus `.epw` weather files, runs damped Gauss–Newton calibration to recover hidden cold-plate fouling and TIM degradation (`r_cond_delta`) with predictive **Days-to-Thermal-Wall**, and replays historical operations in read-only shadow mode to certify verified savings before any live write access.
4. **Heterogeneous Multi-CDU Fleet Straggler Prevention (`fleet.py`):** Optimizes per-CDU `(T_sup, flow)` across clusters with uneven microchannel fouling (`5%–42%`) so synchronous all-reduce training jobs (`MFU_cluster = min_r MFU_r`) run at `100.0%` MFU without uniform-water straggler collapse.
5. **Fail-Closed Industrial Control Plane (`protocols.py`, `server.py`):** Native DMTF Redfish `ThermalEquipment/CDUs` parser + PATCH generator, Modbus TCP holding-register mapping (`40001–40005`), fail-closed `SafetySupervisor` (stale sensor, NaN/Inf, dew-point, slew-rate, manifold $\Delta P$ interlocks), append-only hash-chained SHA-256 `ChainedAuditLedger`, and Prometheus `/metrics` endpoint.
6. **Boardroom CFO HTML Audit Reporting (`reporting.py`):** Exports self-contained dark-mode executive engineering & financial memos (P&L waterfall, WUE/CO2e, 5-year NPV/IRR, N+1 transient survival margins, SHA-256 verification digest) directly from the CLI.

---

## Install & Quick Start

```bash
pip install periastra-coolops
```

Zero external runtime dependencies (pure Python `>= 3.10` standard library `float64`).

### CLI Workflows

```bash
# 1. Run the 10-pillar published-standard validation suite (~0.6 s)
periastra-coolops validate --out validation_report.json
periastra-coolops verify-cert validation_report.json

# 2. Run a full 8,760-hour campus audit + boardroom CFO HTML report
periastra-coolops audit --rack gb200_nvl72 --hub ercot_west_tx --racks 400 \
  --out ercot_audit.json --html-report gb200_ercot_executive_audit.html

# 3. Run 24-hour Bellman DP MPC with peak-demand ratchet shaving
periastra-coolops mpc --rack gb200_nvl72 --hub ercot_west_tx --start-hour 4800

# 4. Run heterogeneous 400-rack (25-CDU) synchronous all-reduce fleet optimization
periastra-coolops fleet --rack gb200_nvl72 --racks 400 --cdus 25 --t-amb 38.0 --rh 0.45

# 5. Replay real BMS telemetry CSV in zero-risk read-only shadow mode
periastra-coolops shadow-replay --csv path/to/bms_telemetry.csv --rack gb200_nvl72 --racks 400

# 6. Simulate a 180-second N+1 CDU pump-trip transient
periastra-coolops simulate-fault --rack gb200_nvl72 --t-sup 31.5 --flow 1.15 --fault cdu_pump_trip

# 7. Launch air-gapped on-prem REST + Prometheus /metrics worker
periastra-coolops serve --host 127.0.0.1 --port 8096
```

### Python SDK

```python
from periastra_coolops import (
    run_full_validation_suite,
    run_campus_audit,
    build_heterogeneous_cluster,
    optimize_heterogeneous_fleet,
    SafetySupervisor,
    ChainedAuditLedger,
    verify_certificate,
)

# Verify physics and control guarantees
val = run_full_validation_suite()
assert val["summary"]["all_passed"]

# Full 8,760-hour PG25 campus financial + N+1 audit
report = run_campus_audit(rack_id="gb200_nvl72", hub_id="ercot_west_tx", n_racks=400, fouling=0.15)
print(report["executive_roi"])
assert verify_certificate(report["audit_certificate"])[0]

# Heterogeneous fleet straggler elimination across 25 unevenly fouled CDUs
cdus = build_heterogeneous_cluster("gb200_nvl72", n_racks=400, n_cdus=25)
fleet = optimize_heterogeneous_fleet(cdus, t_amb_c=38.0, rh_frac=0.45, price_usd_kwh=0.14)
print(fleet["comparison"])
```

### Runnable Examples

- [`examples/gb200_campus_audit.py`](examples/gb200_campus_audit.py) — 400-rack GB200 NVL72 annual audit and SHA-256 verification
- [`examples/n1_pump_trip_certification.py`](examples/n1_pump_trip_certification.py) — 180 s N+1 CDU pump-trip survival comparison
- [`examples/shadow_mode_pilot.py`](examples/shadow_mode_pilot.py) — Gauss–Newton fouling/TIM recovery and 48 h read-only shadow-mode replay
- [`examples/redfish_supervisor_loop.py`](examples/redfish_supervisor_loop.py) — DMTF Redfish PATCH, Modbus TCP `40001–40005`, fail-closed stale-sensor interlock, and hash-chained SHA-256 ledger

### On-Premises HTTP Endpoints (`periastra-coolops serve`)

| Endpoint | Method | Purpose |
| :--- | :---: | :--- |
| `/health` | `GET` | Liveness and supported hardware/hubs |
| `/metrics` | `GET` | Prometheus text exposition format (requests, N+1 failures, physics residual, latency) |
| `/v1/validate` | `GET` | Run 10-pillar published-standard validation suite |
| `/v1/optimize-hour` | `POST` | Single-hour N+1-certified setpoint optimization |
| `/v1/mpc-24h` | `POST` | 24-hour Bellman DP MPC trajectory |
| `/v1/fleet-optimize` | `POST` | Multi-CDU heterogeneous all-reduce straggler prevention |
| `/v1/calibrate` | `POST` | Gauss–Newton BMS telemetry fouling & TIM identification |
| `/v1/redfish-step` | `POST` | Fail-closed Redfish/Modbus supervisor control tick + chained SHA-256 receipt |
| `/v1/simulate-fault` | `POST` | 180 s RK2 N+1 pump-trip or chiller-loss certification |
| `/v1/campus-audit` | `POST` | Full 8,760-hour P&L, WUE, CO2e, NPV/IRR audit |

---

## Enterprise Shadow-Mode Pilots & Custom DCIM Calibration

Periastra Labs delivers **2-week read-only Shadow-Mode Pilots** and **fixed-fee 8,760-hour physics & financial audits** calibrated directly to your site's BMS CSV logs, EnergyPlus weather files, CDU pump curves, cold-plate `R(V)` datasheets, chiller kW/ton tables, and utility demand tariffs. Contact via [swapnilsingh.co.in/contact.html](https://www.swapnilsingh.co.in/contact.html).

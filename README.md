# Periastra CoolOps

**Physics-Exact AI Data-Center Liquid-Cooling (PG25/Water), 3D CAD & CHT-FVM Validation, Bellman MPC, Fleet Straggler Prevention & Redfish Safety Engine**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-d49b54.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20float64)-57bfa1.svg)](#install)
[![Validation: 13/13 Pillars](https://img.shields.io/badge/Validation-13%2F13%20Standards%20%2B%20NS--CFD-57bfa1.svg)](#13-pillar-published-standard--navier-stokes-cfd-validation)
[![CAD: High-Detail STEP/STL/OpenFOAM](https://img.shields.io/badge/CAD-149%2B120%20Solids%20%7C%20STEP%20AP214%20%7C%20OpenFOAM-e4b359.svg)](#3d-cad-geometry--navier-stokes-cht-cfd-validation)
[![Live Control Room](https://img.shields.io/badge/Live%20Control%20Room-swapnilsingh.co.in%2Fcoolops.html-f4be57.svg)](https://www.swapnilsingh.co.in/coolops.html)

**Periastra CoolOps** solves the coupled silicon-leakage, HBM4 thermal-refresh, PG25 hydraulic, and grid-TOU control problem for 120–180 kW direct-liquid-cooled (DLC) AI campuses. Conventional DCIM controllers either over-chill primary loops at static `22 °C` (burning `$1.87M–$5.61M/yr` in avoidable chiller and cooling-tower water expense per 400-rack campus) or raise supply temperature without modeling CMOS subthreshold leakage, JEDEC HBM4 `2^(ΔT/10)` refresh, 180-second N+1 CDU pump-trip survival, or per-CDU cold-plate fouling heterogeneity — causing GPU thermal throttling (`-9%` to `-75%` MFU) and synchronous all-reduce cluster stragglers.

Periastra CoolOps pairs a **watertight parametric 3D CAD & 3D multi-material CHT-FVM validation stack** (`STEP AP214`, binary `STL`, `OBJ/MTL`, `OpenSCAD`, and `OpenFOAM chtMultiRegionFoam`) with a sub-millisecond `float64` control engine (`21,807×` faster than 3D FVM at `1.41 °C` MAE), 24-hour Bellman DP MPC, Gauss–Newton BMS telemetry calibration, fail-closed DMTF Redfish/Modbus supervisory interlocks, and hash-chained SHA-256 operational audit certificates.

**[Interactive 3D CAD & 6-Software Validation Viewer](examples/cad_3d_validation_report.html)** · **[Boardroom CFO Audit Memo](examples/gb200_ercot_executive_audit.html)** · **[Live Control Room](https://www.swapnilsingh.co.in/coolops.html)**

---

## 3D CAD Geometry & Navier–Stokes CHT CFD Validation (`v0.4.0`)

Reproduced via `periastra-coolops validate-3d --cad-dir cad_exports --hours 8760 --out cad_validation_report.json --html examples/cad_3d_validation_report.html`:

### High-Detail Watertight CAD Package (`cad_exports/`)
- **Dual-Blackwell Skived-Fin Microchannel Cold Plate (`149` watertight solids, `0` non-manifold edges):** Chamfered `140 × 110 mm` Cu-11000 baseplate with peripheral mounting flange (`158 × 128 mm`), `8×` M4 spring-loaded torque-limiting hex fasteners, EPDM O-ring perimeter gasket, `84` skived copper microchannels (`w_ch = 0.35 mm`, `H_fin = 3.20 mm`, `D_h = 0.631 mm`, `589.68 cm²` wetted area), brazed top diffuser cover with ribs, `2×` 90° swept elbow UQD quick-disconnect barb couplings with hex flats, CoWoS-L substrate with silicon interposer & `12` MLCC capacitor banks, dual `44 × 36 mm` Blackwell silicon dies, and `8×` HBM4 stacks.
- **42U OCP ORv3 120 kW Rack + 1.35 MW N+1 CDU + Domed TES Tank (`120` watertight solids, `0` non-manifold edges):** `18` 1U compute trays with front bezels (`72` GPUs), `9` NVLink switch trays, vertical 48V copper busbar, DN40 SS316 vertical supply/return headers with swept 90° overhead elbows, ANSI isolation flanges, and `36` curved UQD branch drops (`9.48 L` PG25 holdup), open-frame CDU housing `3×` centrifugal pump volutes + TEFC motors + bolted brazed PHX + Y-strainer + domed expansion vessel, and an ASME-domed stratified TES buffer tank on 4 skid legs with side manway hatch & swept tie-in bridges.
- **Standards-Compliant Exports:** True ISO 10303-21 `STEP AP214` (`MANIFOLD_SOLID_BREP` with explicit `PLANE`, `AXIS2_PLACEMENT_3D`, `VERTEX_POINT`, `EDGE_CURVE`, `ADVANCED_FACE` — `1.14 MB` & `1.79 MB`, importable directly in SolidWorks, FreeCAD, Fusion 360 & Ansys SpaceClaim), binary `STL`, multi-material `OBJ/MTL`, parametric `OpenSCAD`, and a complete 11-file `OpenFOAM chtMultiRegionFoam` case (`0/`, `constant/`, `system/`).

### Real MAC-Grid Navier–Stokes + Conjugate Energy CFD (`cfd_ns.py`) & Closed-Loop Stress Test (`closed_loop_analysis.py`)
- **Staggered MAC-Grid Navier–Stokes Projection Solver (`u, v, p, T` with CG Poisson & two-way `μ(T)` coupling):**
  - PG25 (`25 °C`): `ΔP_channel = 10,823 Pa` (matching exact Poiseuille + entrance flow), `T_j,max = 67.40 °C`, `T_hbm,max = 69.93 °C`, discrete divergence **`||∇·u||_∞ = 3.64e-14`**, First-Law closure **`5.38e-11`**, **Roache 3-Grid Navier–Stokes GCI (`T_j`) = `0.984%`**.
  - DI Water (`25 °C`): `ΔP_channel = 4,700 Pa` (`0.2%` of exact analytical Poiseuille), `T_j,max = 64.98 °C`.
- **Closed-Loop Real-Plant Stress Analysis (`periastra-coolops closed-loop-cfd`, 24 independent Navier–Stokes CFD solves across a 72-hr ERCOT July heatwave + progressive `14% → 30%` fouling + Hour-38 1-of-3 CDU Pump Trip + Hour-52 Stale Redfish Sensor Fault):**
  - Online Gauss–Newton System-ID recovers hidden fouling (`0.1659`) as **`0.1631`** (`0.0028` error) from noisy telemetry.
  - **Periastra CoolOps `v0.4.0` (Online System-ID + Bellman MPC + Redfish `SafetySupervisor`):** **`0 / 6` thermal wall breaches** (`peak T_hbm = 80.95 °C <= 85 °C`), `100.0%` MFU, `6 / 6` hash-chained Redfish receipts verified, beating EnergyPlus/Modelica HVAC Plant-Only MPC (`3 / 6` wall breaches, `peak T_hbm = 97.24 °C`, `79.2%` MFU) by **`+$7,668.73 / hr`** and Legacy Static DCIM by **`+$82.39 / hr`**.
- **3D CHT-FVM & 18-Tray Manifold Parity:** `10`-regime Reynolds-scaled 3D CHT-FVM parity **`MAE = 1.369 °C`** (`T_ret MAE = 0.354 °C`, `R² = 0.824`, **`21,575×`** speedup), Roache 3-grid 3D GCI **`0.169%`**, and 18-tray DN40 hydraulic manifold **`159.54 kPa`** (`0.0` mass conservation error).

---

## 6-Software Quantitative Comparative Benchmark (8,760 Hours, 400× GB200 NVL72, PG25, ERCOT)

Every executable control paradigm evaluated on the **identical 3D-CAD-validated coupled silicon-HBM4-PG25 campus model** (`15%` fouling, full 4-season ERCOT climate + TOU + monthly demand charges + cooling-tower water):

| Software Category & Representative Tools | Latency | 3D CHT Accuracy | Mean PUE | Rack / Fleet MFU | N+1 Fail Hrs | Power Bill / yr | Throttle CapEx Burn / yr | Periastra Net Gain |
| :--- | :--- | :--- | ---: | :---: | :---: | ---: | ---: | ---: |
| **Legacy Static DCIM PID (`22 °C`)**<br>Schneider EcoStruxure / Vertiv Environet / Siemens Desigo | `< 1 ms` | No silicon model | `1.1760` | `100%` / `100%` | `0 hr` | `$64.15M` | `$0` | **`+$2.29M / yr`** |
| **Static ASHRAE Warm Rule (`33 °C`)**<br>Standard ASHRAE W3/W4 Facility Policy | `< 1 ms` | No silicon model | `1.1283` | `100%` / `53.3%` | `8,760 hr` | `$64.51M` | `$0` | **`+$2.14M / yr`** |
| **HVAC Plant-Only MPC (No Silicon Coupling)**<br>EnergyPlus / Modelica Buildings (LBNL) Plant MPC | `50–500 ms` | Unmodeled (`P_IT=const`) | `1.1219` | `91.1%` / `53.3%` | `8,760 hr` | `$64.08M` | `$29.81M` | **`+$31.46M / yr`** |
| **Black-Box PUE-Only ML / RL**<br>Facility PUE Minimizer (No Physics Barriers) | `2–15 ms` | Black-box | `1.1074` | `25.0%` / `25.0%` | `8,760 hr` | `$70.62M` | `$250.00M` | **`+$258.06M / yr`** |
| **Offline 3D CHT-CFD Design Suites**<br>Ansys Fluent/Icepak · Cadence 6SigmaDCX · OpenFOAM | `475 ms` (red.) / `15–90 min` | `0.00 °C` (Ref) | Offline | Offline | Offline | Offline | Offline | Mechanical Design Ref |
| **Periastra CoolOps `v0.3.0`**<br>CAD-Validated Coupled MPC + 180 s N+1 + Redfish | **`0.022 ms`** | **`1.41 °C` MAE** | **`1.1494`** | **`100%` / `100%`** | **`0 hr`** | **`$62.27M`** | **`$0`** | **Baseline (Winner)** |

### Honest Engineering Trade-Offs
- **Detailed Micro-Fin Vortex & Die-Edge Mechanical Design:** Use **Ansys Fluent/Icepak** or **OpenFOAM `chtMultiRegionFoam`**. Periastra CoolOps exports native `STEP AP214` and OpenFOAM cases directly into that workflow.
- **Whole-Building Office/Campus Airside HVAC & Envelope Energy Modeling:** Use **EnergyPlus / Modelica Buildings**. Periastra CoolOps natively ingests EnergyPlus `.epw` weather files.
- **Live 120–180 kW AI DLC Supervisory Control, TOU Arbitrage & Certified N+1 Failover:** **Periastra CoolOps** is purpose-built for sub-millisecond coupled silicon-HBM4-PG25-TOU optimization (`$2.29M/yr` vs. static DCIM, `$31.46M/yr` vs. uncoupled HVAC Plant-Only MPC, `64.29 → 61.89 MW` peak demand shaving, `166,368 m³/yr` water saved, `0` N+1 failures, and `100%` all-reduce fleet MFU).

---

## 13-Pillar Published-Standard & Navier–Stokes CFD Validation (`v0.4.0`)

Reproduced via `periastra-coolops validate --out validation_report.json` (`13 / 13` passed, SHA-256 signed):

| Pillar | Reference Standard / Verification Target | Measured Result |
| :--- | :--- | :--- |
| **01. Fluid Thermophysics** | ASHRAE Fundamentals PG25 (25% propylene glycol) & IAPWS-95 DI water (`20–40 °C`) | Max error: `rho 0.027%`, `cp 0.033%`, `mu 0.241%`, `k 0.923%` |
| **02. Psychrometrics** | ASHRAE Psychrometric Chart Magnus–Tetens dew-point (`T_dew + 2.0 °C` guard) | Max dew-point error: `0.0347 °C` |
| **03. CHT, Hydraulics & Chiller** | Gnielinski (1976) `Nu`, Haaland (1983) `f`, AHRI 550/590 VFD chiller PLR COP | `Nu(10k,6)=77.19`, `f=0.0329`, `COP(55% PLR)=8.20 > COP(100%)=7.69` |
| **04. Hardware Envelope** | NVIDIA GB200 NVL72 / OCP PG25 operating point (`25 °C` supply, `131 LPM`) | `122.2 kW`, `ΔT=13.71 °C`, `T_j=70.38 °C`, `T_hbm=73.13 °C`, `ΔP=160.7 kPa` |
| **05. Conservation Laws** | First-Law enthalpy closure & Gouy–Stodola Second-Law `S_gen > 0` (`24` cases, `4` platforms) | Max 1st-Law error: `3.94e-16` · Min `S_gen`: `8.74 W/K` |
| **06. Transient ODE** | 180 s Heun RK2 N+1 CDU pump-trip grid refinement (`N=30, 60, 120`) | Convergence `0.112 → 0.038 → 0.011 °C` · Integral closure `6.67e-16` |
| **07. 24-Hour Bellman MPC** | Summer ERCOT peak-demand ratchet shaving + `<= 2.0 °C/hr` thermal slew clamp | `+$3.012/rack/day` over myopic, `0.758 kW/rack` shaved, `0` N+1 fails |
| **08. System ID & Shadow Pilot** | Damped Gauss–Newton recovery of hidden fouling (`0.28`) & TIM wear (`0.0022 K/W`) + 48 h replay | Identified `0.2812` & `0.002211 K/W`, `RMSE=0.171 °C`, `$2.89M/yr` savings |
| **09. Fleet Straggler Control** | 400-rack heterogeneous fouling (`5%–42%`) synchronous all-reduce cluster | Uniform warm: `44.09%` MFU (`$21,275/hr` burn) → Periastra: **`100.0%` MFU (`$0/hr`)** |
| **10. Industrial Safety & Ledger** | DMTF Redfish `ThermalEquipment/CDUs`, Modbus `40001–40005`, stale/NaN interlocks, hash-chain | Slew clamp, stale/NaN fail-closed, chain & entry-0 tamper catch: **Passed** |
| **11. 3D CAD, CHT-FVM & Manifold** | `107+79` watertight CAD solids, 18-tray DN40 manifold network, 10-regime 3D FVM parity | `0` non-manifold edges, `164.25 kPa` (`0.0` mass err), `1.41 °C` MAE, `21,807×` speedup |
| **12. 6-Software Benchmark** | Executable comparison vs. Legacy DCIM, ASHRAE Warm, EnergyPlus/Modelica MPC & PUE-ML | Outperforms all baselines on total economic cost with `0` N+1 fails & `100%` fleet MFU |
| **13. MAC Navier–Stokes CFD & Closed-Loop Plant** | Staggered MAC CG-Poisson NS+CHT (`u,v,p,T`, `μ(T)`) + 72 h ERCOT heatwave/fouling/trip closed-loop test | `||∇·u|| = 3.6e-14`, `1st-Law = 5.4e-11`, `0` CoolOps breaches vs `3` HVAC-MPC (`+$7,669/hr`) |

---

## Global 140,160-Hour Verified Benchmark (400-Rack Enterprise AI Campus, PG25, 15% Fouling)

Measured via `periastra-coolops benchmark --racks 400 --fouling 0.15 --hours 8760` across **4 multi-vendor GPU platforms × 4 global hubs × 8,760 hourly points (`140,160` coupled PG25 physics-hours, full matrix in [`global_benchmark_report.json`](global_benchmark_report.json))**:

| GPU Platform (400 Racks) | Global Hub | Legacy PUE | Periastra PUE | Warm / PUE-ML N+1 Fail Hrs | Periastra N+1 Fail Hrs | Total Econ Savings vs Legacy | 5-Yr NPV (TES Retrofit) | Payback |
| :--- | :--- | ---: | ---: | :---: | :---: | ---: | ---: | ---: |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | ERCOT West Texas | `1.176` | **`1.149`** | `8,760` / `8,760` | **`0`** | **`$2,293,038 / yr`** | `$6.56M` | `13.6 mo` |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | PJM Ashburn VA | `1.154` | **`1.135`** | `8,760` / `8,760` | **`0`** | **`$1,870,237 / yr`** | `$4.87M` | `16.7 mo` |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | EU Frankfurt / Milan | `1.141` | **`1.130`** | `8,760` / `8,760` | **`0`** | **`$2,466,598 / yr`** | `$7.25M` | `12.6 mo` |
| **NVIDIA GB200 NVL72** (`47.8 MW`) | APAC Singapore | `1.250` | **`1.184`** | `8,760` / `8,760` | **`0`** | **`$5,611,119 / yr`** | **`$19.80M`** | **`5.6 mo`** |
| **AMD Instinct MI355X DLC** (`55.8 MW`) | APAC Singapore | `1.247` | **`1.240`** | `8,760` / `8,760` | **`0`** | **`$2,672,343 / yr`** | `$8.07M` | `11.7 mo` |
| **NVIDIA HGX H200 DLC** (`19.1 MW`) | APAC Singapore | `1.270` | **`1.178`** | `0` / `8,760` | **`0`** | **`$2,726,832 / yr`** | `$8.29M` | `11.4 mo` |
| **Rubin Ultra 180 kW** (`71.4 MW`) | APAC Singapore | `1.246` | **`1.222`** | `8,760` / `8,760` | **`0`** | **`$4,549,763 / yr`** | **`$15.57M`** | **`6.9 mo`** |

- **Mean annual total economic savings vs. Legacy Chilled Water across all 16 configurations:** **`$2,444,575 / yr`** (peak **`$5,611,119 / yr`**)
- **Max First-Law liquid-loop enthalpy error across all `140,160` hours:** **`4.07e-16`** · **N+1 fail hours:** **`0.0`**

---

## Install & Quick Start

```bash
pip install periastra-coolops
```

Zero external runtime dependencies (pure Python `>= 3.10` standard library `float64`).

### CLI Workflows

```bash
# 1. Export watertight STEP, STL, OBJ/MTL, OpenSCAD & OpenFOAM chtMultiRegionFoam CAD package
periastra-coolops export-cad --out-dir cad_exports

# 2. Run 3D CHT-FVM + Roache GCI + 18-tray manifold + 8,760h 6-software benchmark + 3D HTML viewer
periastra-coolops validate-3d --cad-dir cad_exports --hours 8760 \
  --out cad_validation_report.json --html examples/cad_3d_validation_report.html

# 3. Run the 12-pillar published-standard & 3D CHT validation suite (~6 s)
periastra-coolops validate --out validation_report.json
periastra-coolops verify-cert validation_report.json

# 4. Run a full 8,760-hour campus audit + boardroom CFO HTML memo
periastra-coolops audit --rack gb200_nvl72 --hub ercot_west_tx --racks 400 \
  --out ercot_audit.json --html-report gb200_ercot_executive_audit.html

# 5. Run 24-hour Bellman DP MPC, heterogeneous fleet optimization, or read-only shadow replay
periastra-coolops mpc --rack gb200_nvl72 --hub ercot_west_tx
periastra-coolops fleet --rack gb200_nvl72 --cdus 16 --racks-per-cdu 25
periastra-coolops shadow-replay --rack gb200_nvl72 --racks 400

# 6. Launch air-gapped on-prem REST + Redfish + Prometheus /metrics worker
periastra-coolops serve --host 127.0.0.1 --port 8096
```

### Runnable Examples

- [`examples/cad_3d_cht_and_software_benchmark.py`](examples/cad_3d_cht_and_software_benchmark.py) — Watertight CAD export, Roache GCI, 18-tray manifold, 3D FVM parity, and 6-software benchmark
- [`examples/gb200_campus_audit.py`](examples/gb200_campus_audit.py) — 400-rack GB200 NVL72 annual audit and SHA-256 verification
- [`examples/n1_pump_trip_certification.py`](examples/n1_pump_trip_certification.py) — 180 s N+1 CDU pump-trip survival comparison
- [`examples/shadow_mode_pilot.py`](examples/shadow_mode_pilot.py) — Gauss–Newton fouling/TIM recovery and 48 h read-only shadow-mode replay
- [`examples/redfish_supervisor_loop.py`](examples/redfish_supervisor_loop.py) — DMTF Redfish PATCH, Modbus TCP `40001–40005`, fail-closed stale-sensor interlock, and hash-chained SHA-256 ledger

---

## Enterprise Shadow-Mode Pilots & Custom DCIM Calibration

Periastra Labs delivers **2-week read-only Shadow-Mode Pilots** and **fixed-fee 8,760-hour CAD + physics & financial audits** calibrated directly to your site's BMS CSV logs, EnergyPlus `.epw` weather files, cold-plate `R(V)` datasheets, chiller kW/ton tables, and utility demand tariffs. Contact via [swapnilsingh.co.in/contact.html](https://www.swapnilsingh.co.in/contact.html).

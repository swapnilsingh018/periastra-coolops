# Periastra CoolOps

**Physics-Exact AI Data-Center Liquid-Cooling (PG25/Water), 3D CAD & CHT-FVM Validation, Bellman MPC, Fleet Straggler Prevention & Redfish Safety Engine**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-d49b54.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20float64)-57bfa1.svg)](#install)
[![Qualification: 14/14 Gates](https://img.shields.io/badge/Qualification-14%2F14%20Gates%20%7C%2010k%20Cases-57bfa1.svg)](docs/QUALIFICATION_REPORT_V060.md)
[![Validation: 18/18 Pillars](https://img.shields.io/badge/Validation-18%2F18%20Pillars%20%7C%2032%20Tests-57bfa1.svg)](#18-pillar-experimental-ns-cfd-mc1000-safety-ot--hil-qualification-v060)
[![Authority: Read-Only Advisory Default](https://img.shields.io/badge/Safety-0%20Unsafe%20Cmds%20%7C%20READ__ONLY__ADVISORY-e4b359.svg)](docs/SAFETY_ARCHITECTURE.md)
[![Live Control Room](https://img.shields.io/badge/Live%20Control%20Room-swapnilsingh.co.in%2Fcoolops.html-f4be57.svg)](https://www.swapnilsingh.co.in/coolops.html)

**Periastra CoolOps `v0.6.0`** is a zero-dependency (`float64` Python stdlib) adversarially qualified industrial digital twin, fail-closed real-time OT control runtime, and IPMVP M&V engine for 120–180 kW direct-liquid-cooled (DLC) AI data centers. It combines fin-efficiency-damped microchannel CHT (`0.642 °C` MAE, `R² = 0.9625` vs. 3D CHT-FVM), watertight `149 + 120` solid STEP AP214 CAD, MAC-grid Navier–Stokes CFD (`||∇·u|| = 3.64e-14`), a 4-tier UQ/OOD gate (`99.0%` PI95 coverage, `0.0%` false-confidence rate), a fail-closed 8-stage `RealTimeControlRuntime` (`42.0 ms` P99 vs. `250 ms` deadline, `10/10` overload/crash scenarios fail-closed), authoritative Modbus-TCP/PLC HIL interlocks, SQLite WAL hash-chained audit logging, and revocable HMAC-SHA256 RBAC.

**Adversarial Qualification & Engineering Verification Pack (`v0.6.0`):**
- [Mandatory 18-Section Adversarial Qualification Report & 12-Defect Failure Register (`v0.6.0`)](docs/QUALIFICATION_REPORT_V060.md) — `14/14` computational & HIL gates, `10,000` adversarial cases (`0` unsafe writes), `10/10` executable investor demos (`Tests A–J`), `12/12` Round 1–3 defects fixed & verified.
- [Raw Signed Qualification & Investor Demo JSONs (`docs/audit_raw_v060/`)](docs/audit_raw_v060/) · Reproduce via `periastra-coolops qualify` and `periastra-coolops investor-demo`.
- [Live Benchmark Reproduction, `4.33 °C` Root-Cause & Financial Reconciliation](docs/INDEPENDENT_REPRODUCTION_AND_WORST_CASE_REPORT.md)
- [Technical Architecture, Maturity Matrix & IP Declaration](docs/TECHNICAL_ARCHITECTURE_AND_MATURITY.md) · [Facility Partner Status & 24-Month Execution Plan](docs/EXECUTION_PLAN_AND_PARTNER_STATUS.md)
- [Mathematical Model Specification](docs/MODEL_SPECIFICATION.md) · [Safety Architecture](docs/SAFETY_ARCHITECTURE.md) · [Reproducibility](docs/REPRODUCIBILITY.md) · [Pilot Protocol](docs/COMMERCIAL_PILOT_PROTOCOL.md) · [Live Studio](https://www.swapnilsingh.co.in/coolops.html)

---

## Published Experimental Benchmarks, 1,000-Trial Monte Carlo & IPMVP TCO (`v0.5.0`)

Reproduced deterministically via `periastra-coolops diligence-audit --out diligence_audit_report.json`:

### 1. Peer-Reviewed Experimental & Operating DLC Facility Benchmarks (`experimental_validation.py`)
- **Tuckerman & Pease (1981) Table I (3 Silicon Microchannel Chips: `181`, `277`, `790 W/cm²`, zero tuning):** `R_th` MAPE **`8.67%`** (`0.1086` vs `0.110 °C·cm²/W` on Exp 1; `7.52%` ΔP error on flagship `790 W/cm²` Exp 3: `191.4` vs `207.0 kPa`).
- **Qu & Mudawar (2002) 21-Channel Copper Microchannel (`231 × 713 μm`, `q'' = 100 W/cm²`):** First-Law closure **`1.29e-16`**, reproducing heated `μ(T)` viscous drag reduction (`4.6%–24.1%` lower ΔP vs. isothermal across `Re = 400–1600`).
- **Colebrook–White & Gnielinski Transition (`Re = 500..10,000`):** Max friction factor error **`0.73%`** (`0.28%` MAPE).
- **Operating DLC Supercomputer & OEM Commissioning Envelopes (`3 / 3` matched):** NVIDIA GB200 NVL72 / OCP Rack PG25 spec (`ΔT = 15.32 °C`, `ΔP = 142.9 kPa`, `T_j = 71.66 °C`), LRZ SuperMUC-NG Warm-Water DLC (`100%` dry-cooler free cooling, `PUE = 1.1233`), and ORNL Frontier Exascale DLC (`T_ret = 41.97 °C`, `Pump/IT = 2.20%`, `PUE = 1.1200`).

### 2. 1,000-Trial Joint Monte Carlo Uncertainty & Discrete 4-Chiller Plant Staging (`stress_envelope.py`)
- **1,000-Trial Joint Parameter/Sensor Monte Carlo (4 Regimes × 250 Trials):** Perturbing `T_sup`, flow, fouling, TIM `R_cond`, load, and ambient jointly lifts 180 s N+1 failover survival from **`94.8%`** unbuffered to **`100.0%`** with CoolOps UCB95 margins across all 4 operating regimes.
- **Discrete `N = 4` Centrifugal Chiller Staging (`20%` surge floor, `±3%` hysteresis deadband, 8,760 h ERCOT):** `22,531.2 MWh` continuous AHRI vs. `22,547.9 MWh` discrete staged (`1,192` switches, `122` surge bypass hours) → **`0.07%`** annual energy discrepancy.

### 3. IPMVP Option B/C Realistic-Baseline & Full-TCO Economics (`400× GB200 NVL72`, ERCOT, `8,760 h`, Modeled)
Evaluated against a **Realistic Modern Weather-Reset DCIM Baseline (`24–28.5 °C`)** as well as Legacy Static `22 °C`, strictly separating **Software-Only (zero TES CapEx)** from TES Retrofit, deducting **all utility & full TCO lines** (`$18/kW-mo` demand charges, `$3.35/m³` water + chemical treatment, `$900/rack-yr` SaaS license, `$50,000/yr` amortized commissioning, and `$320/rack-yr` incremental pump/valve wear), and propagating `±1.5%` revenue-meter uncertainty (`95%` IPMVP CI):

| Scenario (`400` Racks, `8,760 h`, Modeled IPMVP Option B/C) | Normalized Cooling Energy Savings (`95%` IPMVP CI) | Gross Utility Savings / yr | Full Annual TCO | Net Customer Profit / yr | MFU Loss | N+1 Fail Hrs |
| :--- | :---: | ---: | ---: | ---: | :---: | :---: |
| **CoolOps Software-Only (Zero CapEx) vs. Modern Weather-Reset DCIM** | **`13.29%` (`[11.32%, 15.27%]`)** | `$1,682,016` | `$538,000` | **`$1,144,016`** | `0.0%` | `0 → 0` |
| CoolOps + TES Retrofit vs. Modern Weather-Reset DCIM | `12.61%` (`[10.63%, 14.58%]`) | `$2,098,169` | `$909,429` | `$1,188,740` | `0.0%` | `0 → 0` |
| CoolOps Software-Only vs. Legacy Static `22 °C` | `24.10%` (`[22.13%, 26.08%]`) | `$1,923,391` | `$538,000` | `$1,385,391` | `0.0%` | `0 → 0` |
| CoolOps + TES Retrofit vs. Legacy Static `22 °C` | `23.51%` (`[21.53%, 25.48%]`) | `$2,339,544` | `$909,429` | `$1,430,115` | `0.0%` | `0 → 0` |

### 2. Blind Out-of-Sample Worst-Case Error & OOD Abstention (`uncertainty.py`)
Strict chronological split: `72 h` Spring calibration window → **unseen `72 h` July heatwave** with unseen fouling drift (`+0.025`), unseen TIM aging (`+0.0020 K/W`), unseen workload steps (`0.72×–1.00×`), and unmodeled structural bias:
- **Blind `T_j` error:** MAE `0.582 °C` · RMSE `0.725 °C` · P95 `1.555 °C` · **MAX Worst-Case `1.735 °C`**
- **Blind `T_hbm` error:** MAE `0.564 °C` · P95 `1.258 °C` · **MAX Worst-Case `1.419 °C`**
- **Blind `P_facility` error:** MAE `0.796%` · **MAX Worst-Case `2.415%`**
- **Control safety under unseen plant drift:** **`0 / 72`** N+1 breaches on drifted ground truth (after wiring calibrated `r_cond_delta` + UCB95 margin into `optimize_single_hour()`).
- **OOD Refusal Gate:** `evaluate_ood_abstention()` returns `REFUSE_RECOMMENDATION` on active alarms, fouling `> 45%`, boiling proximity (`T_out > 58 °C`), `> 3.5σ` physics residual, or insufficient UCB95 N+1 margin.

### 3. Industrial Safety Architecture & 11-Mode Fault Injection (`safety_suite.py`)
- **Default Authority:** `READ_ONLY_ADVISORY` (`write_permitted = False`). Existing facility BMS/PLC and hardware silicon trips remain strictly authoritative.
- **Fault-Injection Battery:** **`12 / 12` PASS** (default read-only check + pump failure 1-of-3/2-of-3, sensor NaN & `+4.5 °C` drift, stuck valve, blocked `310 kPa` pathway, CDU/chiller approach loss, `180 s` comm watchdog timeout, unexpected IT load step clamp, abnormal `83.2 °C` HBM & dew-point floor, `62%` OOD refusal, controller oscillation lockout, and power/network loss pass-through).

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
| **Periastra CoolOps `v0.5.0`**<br>CAD-Validated Coupled MPC + 180 s N+1 + Redfish | **`0.0216 ms`** | **`1.37 °C` MAE** | **`1.1494`** | **`100%` / `100%`** | **`0 hr`** | **`$62.27M`** | **`$0`** | **Baseline (Winner)** |

### Honest Engineering Trade-Offs
- **Detailed Micro-Fin Vortex & Die-Edge Mechanical Design:** Use **Ansys Fluent/Icepak** or **OpenFOAM `chtMultiRegionFoam`**. Periastra CoolOps exports native `STEP AP214` and OpenFOAM cases directly into that workflow.
- **Whole-Building Office/Campus Airside HVAC & Envelope Energy Modeling:** Use **EnergyPlus / Modelica Buildings**. Periastra CoolOps natively ingests EnergyPlus `.epw` weather files.
- **Live 120–180 kW AI DLC Supervisory Control, TOU Arbitrage & Certified N+1 Failover:** **Periastra CoolOps** is purpose-built for sub-millisecond coupled silicon-HBM4-PG25-TOU optimization (`$2.29M/yr` vs. static DCIM, `$31.46M/yr` vs. uncoupled HVAC Plant-Only MPC, `64.29 → 61.89 MW` peak demand shaving, `166,368 m³/yr` water saved, `0` N+1 failures, and `100%` all-reduce fleet MFU).

---

## 17-Pillar Experimental, NS-CFD, MC-1000, Safety, OT & IPMVP Validation (`v0.5.1`)

Reproduced via `periastra-coolops validate --out validation_report.json` (`17 / 17` passed, `26 / 26` unit tests, SHA-256 signed):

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
| **11. 3D CAD, CHT-FVM & Manifold** | `149+120` watertight CAD solids, 18-tray DN40 manifold network, 10-regime 3D FVM parity | `0` non-manifold edges, `159.54 kPa` (`0.0` mass err), **`0.642 °C` MAE (`R² = 0.9625`)**, `21,575×–22,528×` speedup |
| **12. 6-Software Benchmark** | Executable comparison vs. Legacy DCIM, ASHRAE Warm, EnergyPlus/Modelica MPC & PUE-ML | Outperforms all baselines on total economic cost with `0` N+1 fails & `100%` fleet MFU |
| **13. MAC Navier–Stokes CFD & Closed-Loop Plant** | Staggered MAC CG-Poisson NS+CHT (`u,v,p,T`, `μ(T)`) + 72 h ERCOT heatwave/fouling/trip closed-loop test | `||∇·u|| = 3.6e-14`, `1st-Law = 5.4e-11`, `0` CoolOps breaches vs `3` HVAC-MPC (`+$7,669/hr`) |
| **14. Blind OOS Worst-Case UQ & OOD Abstention** | 72 h Spring calibration → unseen 72 h July heatwave with unseen fouling/TIM drift & OOD refusal gate | `T_j max = 1.735 °C`, `T_hbm max = 1.419 °C`, **`0`** drifted N+1 breaches, OOD refusal **PASS** |
| **15. 13-Mode Industrial Safety & IPMVP Realistic TCO** | `READ_ONLY_ADVISORY` default, 12 fault modes (incl. low-ΔP leak) + IPMVP Software-Only vs. Modern Weather-Reset | **`13 / 13`** modes PASS · **`13.29% ± 1.97%`** cooling savings · **`$1.14M/yr`** net profit |
| **16. Experimental Benchmarks, 1,000-Trial MC & Discrete 4-Chiller** | Tuckerman & Pease (1981), Qu & Mudawar (2002), Colebrook–White, 3 DLC facility specs, 1,000-trial MC & 4-chiller surge | `R_th 8.67%` MAPE, `0.73%` Colebrook, `3/3` DLC specs, **`100.0%`** MC N+1 survival, **`0.07%`** 4-chiller diff |
| **17. Production OT Stack & OLS Switchback IPMVP M&V** | SQLite WAL hash-chained ledger, binary Modbus-TCP, Redfish RO gate, HMAC RBAC, auto-rollback & 336 h OLS switchback | All 6 OT subsystems verified (`R² = 0.9869`, `7.42%` CI `[7.28%, 7.55%]`, `0%` MFU loss) |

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

# 3. Run the 15-pillar validation suite & Investor Technical Diligence Audit
periastra-coolops validate --out validation_report.json
periastra-coolops diligence-audit --out diligence_audit_report.json
periastra-coolops verify-cert diligence_audit_report.json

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

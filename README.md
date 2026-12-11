# Periastra CoolOps

**Physics-Exact AI Data-Center Liquid-Cooling (PG25/Water), 3D CAD & CHT-FVM Validation, Bellman MPC, Fleet Straggler Prevention & Redfish Safety Engine**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-d49b54.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20float64)-57bfa1.svg)](#install)
[![Validation: 12/12 Pillars](https://img.shields.io/badge/Validation-12%2F12%20Standards%20%2B%203D%20CHT-57bfa1.svg)](#12-pillar-published-standard--3d-cht-validation)
[![CAD: Watertight STEP/STL/OpenFOAM](https://img.shields.io/badge/CAD-STEP%20%7C%20STL%20%7C%20OBJ%20%7C%20OpenFOAM-e4b359.svg)](#3d-cad-geometry--3d-cht-fvm-validation)
[![Live Control Room](https://img.shields.io/badge/Live%20Control%20Room-swapnilsingh.co.in%2Fcoolops.html-f4be57.svg)](https://www.swapnilsingh.co.in/coolops.html)

**Periastra CoolOps** solves the coupled silicon-leakage, HBM4 thermal-refresh, PG25 hydraulic, and grid-TOU control problem for 120–180 kW direct-liquid-cooled (DLC) AI campuses. Conventional DCIM controllers either over-chill primary loops at static `22 °C` (burning `$1.87M–$5.61M/yr` in avoidable chiller and cooling-tower water expense per 400-rack campus) or raise supply temperature without modeling CMOS subthreshold leakage, JEDEC HBM4 `2^(ΔT/10)` refresh, 180-second N+1 CDU pump-trip survival, or per-CDU cold-plate fouling heterogeneity — causing GPU thermal throttling (`-9%` to `-75%` MFU) and synchronous all-reduce cluster stragglers.

Periastra CoolOps pairs a **watertight parametric 3D CAD & 3D multi-material CHT-FVM validation stack** (`STEP AP214`, binary `STL`, `OBJ/MTL`, `OpenSCAD`, and `OpenFOAM chtMultiRegionFoam`) with a sub-millisecond `float64` control engine (`21,807×` faster than 3D FVM at `1.41 °C` MAE), 24-hour Bellman DP MPC, Gauss–Newton BMS telemetry calibration, fail-closed DMTF Redfish/Modbus supervisory interlocks, and hash-chained SHA-256 operational audit certificates.

**[Interactive 3D CAD & 6-Software Validation Viewer](examples/cad_3d_validation_report.html)** · **[Boardroom CFO Audit Memo](examples/gb200_ercot_executive_audit.html)** · **[Live Control Room](https://www.swapnilsingh.co.in/coolops.html)**

---

## 3D CAD Geometry & 3D CHT-FVM Validation (`v0.3.0`)

Reproduced via `periastra-coolops validate-3d --cad-dir cad_exports --hours 8760 --out cad_validation_report.json --html examples/cad_3d_validation_report.html`:

### Watertight Multi-Format CAD Package (`cad_exports/`)
- **Dual-Blackwell Skived-Fin Microchannel Cold Plate (`107` watertight solids, `0` non-manifold edges, `1,420` tris):** `140 × 110 mm` Cu-11000 baseplate (`2.2 mm`), `84` skived microchannels (`w_ch = 0.35 mm`, `H_fin = 3.20 mm`, `D_h = 0.631 mm`, `589.68 cm²` wetted area), dual `44 × 36 mm` Blackwell silicon dies, `8×` HBM4 stacks, Indium TIM, CoWoS substrate, and G1/4" UQD barb ports.
- **42U OCP ORv3 120 kW Rack + 1.35 MW N+1 CDU + TES Tank (`79` watertight solids, `0` non-manifold edges, `2,764` tris):** `18` 1U liquid-cooled compute trays (`72` GPUs), `9` NVLink switch trays, vertical DN40 SS316 supply/return headers with `36` UQD branch drops (`9.48 L` rack PG25 holdup), `3×` N+1 CDU pumps, brazed-plate HX, and `6.434 m³` stratified TES tank (`74.52 kWh_th` at `ΔT = 10 K`).
- **Exported Standards:** ISO 10303-21 `STEP AP214` (SolidWorks / FreeCAD / Fusion / Ansys SpaceClaim), binary `STL`, multi-material `OBJ/MTL`, parametric `OpenSCAD`, and a ready-to-run `OpenFOAM chtMultiRegionFoam` unit-cell case (`cad_exports/openfoam_coldplate_cht/`).

### 3D Spatial FVM & 18-Tray Manifold Verification
- **Roache (1998) 3-Grid GCI Study (`560 → 1,600 → 3,696` 3D FVM cells):** Peak `T_j = 67.34 → 68.16 → 68.11 °C`, **`GCI_fine = 0.097%`**, `Δ(fine - med) = -0.053 °C`, discrete First-Law conservation `<= 1.34e-9`.
- **18-Tray DN40 Hydraulic Manifold Network:** Exact `0.0` mass conservation error across `18` parallel UQD + cold-plate branches (`117.0 LPM`), total loop `ΔP = 164.25 kPa` (vs. `165.0 kPa` GB200 nominal), quantifying `9.96%` real tray flow maldistribution (`6.266 → 6.914 LPM`).
- **10-Regime Parity (3D CAD CHT-FVM vs. Periastra CoolOps Fast Control Core, `20–35 °C`, `0.80×–1.25×` flow, `0–30%` fouling, PG25 & DI water, TIM wear):**
  - Peak Junction `T_j`: **`MAE = 1.408 °C`**, `RMSE = 1.708 °C`, `R² = 0.863`
  - Rack Return `T_ret`: **`MAE = 0.340 °C`**
  - Wall-Clock Speedup: **`21,807×` faster** (`0.0218 ms` vs. `475 ms` reduced 3D FVM; `> 1,000,000×` faster than full 3D Navier–Stokes CFD)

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

## 12-Pillar Published-Standard & 3D CHT Validation (`v0.3.0`)

Reproduced in `~6.0 s` via `periastra-coolops validate --out validation_report.json` (`12 / 12` passed, SHA-256 signed):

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

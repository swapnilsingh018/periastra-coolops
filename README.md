# Periastra CoolOps

**Physics-Exact AI Data-Center Liquid-Cooling, Silicon-Leakage & Grid-TOU Co-Optimizer with Certified N+1 Fault Survival**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-d49b54.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20float64)-57bfa1.svg)](#install)
[![Live Control Room](https://img.shields.io/badge/Live%20Control%20Room-swapnilsingh.co.in%2Fcoolops.html-f4be57.svg)](https://www.swapnilsingh.co.in/coolops.html)

> **Solving the "PUE Paradox" on 120–180 kW AI Racks:** Standard DCIM controllers either over-chill liquid loops at static `22 °C` (burning `$1.5M–$3.6M/yr` in wasted chiller power per 400-rack campus) or blindly push warm supply water to chase lower PUE — silently inflating CMOS silicon leakage + JEDEC HBM4 `2^(ΔT/10)` refresh power, throttling GPU training MFU (`-6%` to `-75%`), and failing 180-second N+1 CDU pump-trip failover. **Periastra CoolOps** jointly optimizes `(T_sup, flow, power_cap, TES_buffer)` for minimum **`$/Effective-PFLOP-hr`** with **`4.09e-16` First-Law closure**, **`0 / 105,120` N+1 pump-trip failures**, and **SHA-256 Operational Sign-Off Certificates**.

**[Launch the Live Interactive AI Data-Center Control Room →](https://www.swapnilsingh.co.in/coolops.html)**

---

## Global 105,120-Hour Verified Benchmark (400-Rack Enterprise AI Campus, 15% Fouling)

Measured via `periastra-coolops benchmark --racks 400 --fouling 0.15 --hours 8760` across **4 global climate/TOU hubs × 3 liquid-cooled GPU rack platforms × 8,760 hourly points (`105,120` coupled physics-hours, `22.8 s` wall time)**:

| GPU Platform | Global Hub | Legacy PUE | Periastra PUE | Warm / PUE-ML N+1 Fail Hrs | Periastra N+1 Fail Hrs | Power Bill Savings vs Legacy | 5-Yr NPV (TES Retrofit) | Payback |
| :--- | :--- | ---: | ---: | :---: | :---: | ---: | ---: | ---: |
| **GB200 NVL72** (`48 MW`) | ERCOT West Texas | `1.186` | **`1.156`** | `8,760` / `8,760` | **`0`** | **`$1,616,966 / yr`** | `$3.86M` | `19.3 mo` |
| **GB200 NVL72** (`48 MW`) | PJM Ashburn VA | `1.160` | **`1.136`** | `8,760` / `8,760` | **`0`** | **`$1,484,716 / yr`** | `$3.33M` | `21.0 mo` |
| **GB200 NVL72** (`48 MW`) | EU Frankfurt / Milan | `1.144` | **`1.125`** | `8,760` / `8,760` | **`0`** | **`$2,539,353 / yr`** | `$7.54M` | `12.3 mo` |
| **GB200 NVL72** (`48 MW`) | APAC Singapore | `1.275` | **`1.212`** | `8,760` / `8,760` | **`0`** | **`$3,531,323 / yr`** | **`$11.50M`** | **`8.8 mo`** |
| **HGX H200 DLC** (`19 MW`) | APAC Singapore | `1.292` | **`1.192`** | `0` / `8,760` | **`0`** | **`$2,584,758 / yr`** | `$7.72M` | `12.1 mo` |
| **Rubin Ultra 180 kW** (`71 MW`) | EU Frankfurt / Milan | `1.135` | **`1.127`** | `8,760` / `8,760` | **`0`** | **`$3,602,199 / yr`** | **`$11.78M`** | **`8.7 mo`** |

- **Mean annual hard power-bill savings vs. Legacy Chilled Water across all 12 campus configs:** **`$2,096,066 / yr`** (peak **`$3,602,199 / yr`**)
- **Max First-Law liquid-loop enthalpy error across all `105,120` hours:** **`4.09e-16`**
- **Total N+1 CDU pump-trip failure hours across all `105,120` hours:** **`0.0`** (vs `70,080` for static ASHRAE warm-water and `105,120` for greedy PUE-only ML)
- **Cold-plate fouling resilience (`0% → 60%` fouling, ERCOT GB200):** Sustains **`100.00%` MFU** and **`0` N+1 fail hours** while static warm-water collapses from `100% → 25.0%` MFU (`$258M/yr` CapEx throttling loss!).

---

## Coupled Multiphysics Architecture

1. **Exact 2×2 Damped Newton Silicon–HBM4–CHT Core:** Solves coupled CMOS subthreshold leakage ($P_{\text{leak}} \propto e^{\gamma(T_j - 65)}$), JEDEC HBM4 refresh ($2^{(T_{\text{HBM}} - 65)/10}$), and turbulent Gnielinski/Dittus–Boelter cold-plate resistance ($R_{\text{conv}} \propto \dot{V}^{-0.8}$) to `1e-12` in ~5 iterations.
2. **Darcy–Weisbach Hydraulics + Plant Economizer COP:** Couples quadratic manifold pressure drop, cubic pump affinity ($\propto \dot{V}^3$), dry-cooler free-cooling economizer fraction, complete centrifugal chiller plant COP (`2.4–7.2`), and Thermal Energy Storage (TES) chilled-water TOU arbitrage.
3. **180-Second RK2 N+1 Fault Transient Certifier:** Integrates the coupled rack-coolant & silicon thermal-inertia ODE under instantaneous 1-of-3 CDU pump trips and chiller-loss upsets with `<= 4.7e-16` integral energy closure, rejecting any setpoint that breaches `83 °C` GPU die or `85 °C` HBM4 limits.
4. **Canonical SHA-256 Operational Sign-Off Receipts:** Every hourly optimization and annual audit emits a deterministic SHA-256 receipt (`periastra.coolops.cert.v1`) with `15/15` tamper-protected fields.

---

## Install & Quick Start

```bash
pip install periastra-coolops
```

### Python SDK
```python
from periastra_coolops import run_campus_audit, verify_certificate

report = run_campus_audit(rack_id="gb200_nvl72", hub_id="ercot_west_tx", n_racks=400, fouling=0.15)
print(report["executive_roi"])
assert verify_certificate(report["audit_certificate"])[0]
```

### CLI & On-Premises REST Worker
```bash
# Run a full 8,760-hour 4-strategy enterprise campus audit
periastra-coolops audit --rack gb200_nvl72 --hub apac_singapore --racks 400 --out sg_audit.json
periastra-coolops verify-cert sg_audit.json

# Simulate a 180-second N+1 CDU pump-trip transient
periastra-coolops simulate-fault --rack gb200_nvl72 --t-sup 32.0 --flow 1.0 --fault cdu_pump_trip

# Launch air-gapped on-prem HTTP+JSON worker (32 concurrent calls verified in 0.13s)
periastra-coolops serve --host 127.0.0.1 --port 8096
```

## Enterprise Custom Campus Audits & DCIM Integration

Periastra Labs delivers **fixed-fee 8,760-hour physics & financial audits** calibrated to your exact CDU curves, cold-plate `R(V)` datasheets, chiller kW/ton tables, and local utility tariffs. Contact via [swapnilsingh.co.in/contact.html](https://www.swapnilsingh.co.in/contact.html).

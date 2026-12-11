# Periastra CoolOps — Real-Facility Pilot Protocol, Product Architecture, IP & 24-Month Execution Plan

**Document Purpose:** Concrete technical and commercial protocol to transition Periastra CoolOps from verified simulation (`v0.5.0`) to independently measured real-facility validation and repeatable enterprise software deployment.

---

## 1. Real-Facility Validation & Shadow-Mode Pilot Protocol (Investor Challenge Sec. 2)

### 1.1 Mandatory 12-Channel Synchronized Telemetry Interface
Implemented in `periastra_coolops/uncertainty.py` (`FacilityTelemetryRecord`, `load_facility_telemetry_csv`, `audit_telemetry_quality`). Before any model fitting begins, `audit_telemetry_quality()` checks sampling completeness, timestamp monotonicity, sensor range bounds, and active alarm codes across all 12 required facility channels:

1. `timestamp_utc` — ISO-8601 synchronized clock (≤ 1 s NTP skew between GPU DCGM and BMS/CDU historian)
2. `gpu_power_kw` & `gpu_util_pct` — Rack IT power consumption, utilization, and workload MFU throughput
3. `t_j_max_c` & `t_hbm_max_c` — Peak GPU junction and HBM stack telemetry (Redfish / NVIDIA DCGM)
4. `t_sup_c` & `t_ret_c` — Rack coolant supply and return temperatures (NIST-traceable RTDs, `±0.15 °C`)
5. `flow_lpm` & `dp_kpa` — Rack/CDU coolant volumetric flow rate (`±1.5%`) and differential pressure (`±2.0 kPa`)
6. `pump_speed_pct` & `pump_power_kw` — CDU pump VFD speed and metered electrical power
7. `cdu_hx_approach_c` — Primary-to-secondary CDU plate heat-exchanger approach temperature
8. `facility_water_t_sup_c` & `facility_water_flow_lpm` — Facility chilled/condenser water loop state
9. `chiller_tower_power_kw` — Metered chiller + dry-cooler/tower heat-rejection electrical load (`±1.5%` revenue-grade)
10. `t_amb_c` & `rh_pct` — Local site dry-bulb ambient temperature and relative humidity (for wet-bulb & dew-point)
11. `alarm_code` & `operating_state` — Active BMS/CDU alarm flags and maintenance/bypass indicators
12. `elec_tariff_usd_kwh`, `demand_charge_usd_kw_mo`, `water_cost_usd_m3`, `mfu_throughput_norm` — Actual site tariffs, demand charges, water/chemical costs, and workload throughput (to prove zero IT degradation)

### 1.2 Blind Chronological Validation Protocol (No Facility Manipulation)
1. **Days 1–7 (Calibration Window A — Read-Only):** Ingest 168 hours of normal facility operation without touching any setpoint. Fit only physically interpretable site parameters (`fouling`, `r_cond_delta`, chiller COP scale, CDU pump head curve). Freeze parameter vector with SHA-256 hash.
2. **Days 8–14 (Blind Held-Out Window B — Read-Only):** Independent site engineer or third-party commissioning agent supplies the next 168 hours of unseen weather/workload telemetry (never disclosed during Window A). Evaluate MAE, RMSE, P95, P99, and **MAX worst-case error** on `T_j`, `T_HBM`, `T_ret`, `ΔP`, and `P_facility`.
3. **Pass/Fail Gate to Advisory & Controlled Pilot:**
   - **PASS:** Blind worst-case `T_j`/`T_HBM` error `< 2.5 °C`, blind facility power RMSE `< 2.5%`, zero false negatives on active alarms, and independent engineer sign-off on calibration report.
   - **FAIL:** If blind error exceeds threshold, stop pilot progression and diagnose physical mismatch before any control recommendation is proposed.

### 1.3 Controlled Pilot & IPMVP Option B/C Measurement & Verification
- **Control Design:** Randomized or alternating 48-hour ON/OFF blocks (CoolOps Bounded Supervisory `±1.5 °C` vs. existing Facility BMS Weather-Reset Baseline) normalized via IPMVP Option B/C regression for ambient dry-bulb, wet-bulb, IT kW, and workload utilization.
- **Economic Acceptance Threshold:** Normalized cooling-energy savings within or above the **5–10% target band** with 95% confidence interval strictly exceeding combined meter + model uncertainty (`CI_lower > 0%`), **zero** GPU thermal throttling / MFU loss (`ΔMFU ≥ -0.1%`), and **zero** safety interlock violations. If measured savings fall inside measurement uncertainty, the claim is withdrawn.

---

## 2. Defensible Competitive Differentiation (Investor Challenge Sec. 6)

| Question | Existing BMS / DCIM / Black-Box AI Controls | Periastra CoolOps Architecture |
| :--- | :--- | :--- |
| **Core Physics Coupling** | Optimizes facility PUE or static supply schedules (`T_sup(T_amb)`) without coupling GPU CMOS leakage, JEDEC HBM4 `2^(ΔT/10)` refresh power, or 180 s N+1 transient survival. | Solves coupled electro-thermal fixed point + exact 180 s RK2 N+1 pump-trip survival + 3D CHT-FVM/NS verification directly on `(T_sup, flow, power_cap)` for minimum `$/eff-PFLOP-hr`. |
| **Worst-Case Safety & OOD Refusal** | Black-box RL/ML controllers lack physics residuals and extrapolate silently during fouling or sensor drift; static BMS over-cools conservatively or breaches N+1 in warm-water mode. | Explicit `evaluate_ood_abstention()` refuses recommendations on `> 3.5σ` physics residuals, active alarms, boiling proximity, or insufficient UCB95 N+1 headroom; `READ_ONLY_ADVISORY` default. |
| **Vendor Agnosticism** | Cooling OEM software (Vertiv, Schneider, CoolIT) is tied to single-vendor CDU/chiller ecosystems. | Hardware-agnostic adapter (`hardware.py`, `protocols.py`) supporting GB200 NVL72, B200, H200, MI355X, and Gaudi-3 across mixed CDU/chiller plants via Redfish + BACnet/Modbus. |
| **Commissioning Effort & Founder Independence** | Custom CFD/digital-twin consultancies require 8–16 weeks of manual meshing per hall. | Standardized declarative JSON rack/plant config + automated 12-channel CSV calibration (`calibration.py`) targeting **≤ 5 engineering days** per site via repeatable Docker/CLI playbook. |
| **Compounding Proprietary Moat** | Static rule tables do not improve across deployments. | Once multi-site telemetry licenses are active, Periastra accumulates real cross-OEM fouling kinetics, TIM aging curves, and transient N+1 failover signatures across liquid-cooled AI clusters. |

---

## 3. Product Architecture & Intellectual Property Position (Investor Challenge Sec. 7)

### 3.1 Repeatable Software Architecture (Not a Custom Consultancy)
- **Zero-Dependency Core Engine:** Pure Python `float64` (`periastra_coolops`) deployable inside an air-gapped OT container with deterministic CLI (`periastra-coolops`) and localhost JSON HTTP worker (`server.py`).
- **Standardized Site Onboarding:** New sites are onboarded via a version-controlled JSON hardware/tariff profile + 12-channel CSV/historian bridge — no source code forks or founder-led bespoke solver rewrites per customer.
- **Release Management:** Semantic versioning (`v0.5.0`), automated GitHub Actions CI across Python 3.10–3.12, frozen `validation_report.json` + `diligence_audit_report.json` per tag.

### 3.2 Intellectual Property & Licensing Clarity
- **Sole Origin & Clean Chain of Title:** 100% of the `periastra-coolops` codebase, CAD geometry generators, MAC-grid NS-CFD solver, 3D CHT-FVM solver, safety guard, and IPMVP M&V engine were authored solely by Swapnil Kumar Singh (founder, Periastra Labs) with zero third-party contractors, zero university IP encumbrances, and zero external runtime library dependencies.
- **Open-Core vs. Commercial Licensing Boundary:**
  - *Open Reference Core (`periastra-coolops`, Apache-2.0):* Single-rack physics, numerical validation suite, CAD/CFD reproducibility, and single-site CLI audit — intentionally open so investors and facility engineers can independently verify every equation.
  - *Commercial Enterprise Edition (Proprietary Subscription):* Multi-hall fleet orchestration, production BACnet/IP + Modbus-TCP + Redfish HA connectors, automated continuous drift/fouling re-identification, SOC-2/OT audit dashboards, SLA support, and multi-site telemetry learning.
- **Customer Contract Rule (Anti-Consultancy Guardrail):** All pilot and enterprise MSAs strictly preserve Periastra's ownership of background IP and all generic model/software improvements; customers own their raw site data and grant Periastra a non-exclusive license to use anonymized physical residuals (fouling/TIM/HX degradation curves) to improve core models.

---

## 4. Commercial Customer Development & Unit Economics (Investor Challenge Sec. 8)

### 4.1 Honest Current Status
- **Paying Customers Today:** `0`
- **Active Physical Facility Partners Today:** `0` (actively targeting first instrumented shadow-mode partner)
- **Immediate Customer Development Target (Months 0–6):** Structured discovery with **15–20** Tier-2/3 neoclouds, colocation operators deploying GB200/H200 DLC pods, and national/university HPC liquid-cooled centers; identify budget & uptime owners (VP Data Center Operations / Chief Engineer); convert to **≥ 1 instrumented shadow validation site** and **≥ 3 paid pilot agreements** (`$25k–$45k` paid 90-day pilot credited toward annual SaaS). Free pilots are explicitly rejected as proof of commercial demand.

### 4.2 Software Unit Economics (Illustrative 400-Rack / 48 MW AI Campus Target)
- **List Annual SaaS Pricing:** `$900 / rack / year` (`$360,000 / yr` per 400-rack campus; `~20%` of simulated `$1.80M/yr` gross utility savings against realistic modern weather-reset DCIM, leaving `$1.26M/yr` net profit after SaaS, `$128k/yr` incremental pump/valve wear, and `$50k/yr` amortized commissioning).
- **One-Time Commissioning Fee:** `$50,000` (covers 12-channel historian hookup, 14-day blind OOS validation, and BMS safety interlock acceptance testing; amortized over 1 year in conservative TCO table).
- **Target Steady-State Gross Margin:** `80–85%` on recurring SaaS (on-prem container, zero cloud GPU inference burn, remote monitoring support).
- **Expected Enterprise Sales Cycle:** `6–9 months` (2 months technical diligence + 3 months paid shadow/bounded pilot + 1–4 months procurement/security review).

---

## 5. 24-Month Milestone Plan & Explicit Pass/Fail Stop Criteria (Investor Challenge Sec. 9–10)

| Phase | Timeline | Concrete Deliverable | Formal Pass / Fail Gate |
| :--- | :---: | :--- | :--- |
| **Phase 1: Technical Transparency** | Months 0–3 | Frozen `v0.5.0` release, reproducible benchmarks, independent third-party code/physics review, clean IP assignment, signed MOU with 1 instrumented DLC facility. | **PASS:** Independent reviewer reproduces `15/15` pillars & `diligence-audit`; 1 real facility data partner secured. **FAIL:** Benchmarks unreproducible or zero real facility access by Month 3. |
| **Phase 2: Physical Digital-Twin Validation** | Months 4–6 | 12-channel real telemetry ingestion, Window-A calibration, Window-B blind held-out test audited by independent engineer. | **PASS:** Blind worst-case `T_j`/`T_HBM` `< 2.5 °C`, power RMSE `< 2.5%`, clean OOD refusal behavior. **FAIL:** Model fails blind physical telemetry -> stop control deployment. |
| **Phase 3: Operational & Paid Proof** | Months 7–12 | Read-only shadow mode → operator-approved bounded supervisory pilot; IPMVP Option B/C normalized M&V; live BMS interlock fault test; first paid conversion. | **PASS:** `5–10%` normalized cooling savings (`95% CI > 0%`), `0%` MFU loss, `0` safety trips, ≥ 1 paying customer. **FAIL:** Savings within measurement noise or safety interlock failure. |
| **Phase 4: Multi-Site Repeatability** | Months 13–18 | Deploy across ≥ 2 distinct GPU/CDU/chiller architectures with ≤ 5-day standardized commissioning (non-founder engineer led); ≥ 3 paid pilots → ≥ 2 annual contracts. | **PASS:** Repeatable non-founder commissioning + multi-site paid annual renewals. **FAIL:** Requires bespoke founder engineering at each site. |
| **Phase 5: Commercial Scale** | Months 19–24 | `5–10` paying facilities, documented ARR & gross margins, OEM/colocation channel partnership. | **PASS:** Verified recurring SaaS economics & repeatable deployment velocity. |

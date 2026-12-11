# Periastra CoolOps — Facility Partnership Status & 24-Month Execution Plan (Deliverables F & G)

**Document Date:** 2026-12-12  
**Next Milestone:** Not `v0.6.0` — **One independently verified, real-facility shadow-mode & controlled pilot validation.**

---

## Deliverable F — Candid Status of Real Data-Centre Partnerships & Pilots

| Item | Current Status (2026-12-12) |
| :--- | :--- |
| **Signed Industrial Facility Pilot Agreements** | **`0`** |
| **Active Real Operating Facility Telemetry Streams** | **`0`** |
| **Paying Enterprise Customers** | **`0`** |
| **Completed External Independent Third-Party CFD/Thermal Review** | **`0`** *(Frozen `v0.5.0` package & raw reproduction logs are now ready for immediate handoff to an external reviewer)* |

### Immediate Partner Acquisition Strategy (No Free Unstructured Pilots as Commercial Proof)
To avoid burning 12 months chasing hyperscalers with 18-month procurement walls, Periastra Labs is targeting **three accessible, instrumented DLC facility archetypes** (a 400-rack campus is not required — a single 4–16 rack liquid-cooled pod with one CDU and revenue sub-metering is sufficient for Phase 3–4):

1. **European / US University & National HPC Liquid-Cooled Centers** (e.g., CINECA Leonardo / EuroHPC partners in Italy/EU, regional academic GPU DLC pods) — ideal for **Phase 3 blind physical digital-twin validation** (8–12 weeks synchronized DCGM + CDU + chiller historian access).
2. **Tier-2/3 GPU Neoclouds & AI Colocation Operators** deploying 1–5 MW NVIDIA GB200/H200/B200 DLC pods — ideal for **Phase 4–5 paid read-only shadow → bounded supervisory pilot** (`$25k–$45k` paid 90-day pilot credited toward annual SaaS).
3. **Liquid-Cooling OEM / CDU Integrator Test Loops** (CDU manufacturers & modular AI-pod integrators with instrumented 100–500 kW thermal test stands) — ideal for **Phase 4 physical fault-injection testing** (pump trip, stuck valve, low-ΔP leak, stale comms) without putting production customer GPUs at risk.

---

## Deliverable G — Structured 24-Month Execution Plan (Phases 1–7, Costs, Owners & Stop Gates)

### Resource & Cost Structure (Months 0–12 Lean Validation Budget: `$185,000`)

| Cost Category | Months 0–6 | Months 7–12 | 12-Month Total | Named Responsibility |
| :--- | ---: | ---: | ---: | :--- |
| Independent External Thermal/CFD Reviewer (PhD/PE consultant) | `$18,000` | `$12,000` | `$30,000` | External Reviewer (selected jointly with investor) |
| OT/BMS Integration Engineer (contract/hire: BACnet/Modbus/Redfish + TLS/RBAC) | `$35,000` | `$45,000` | `$80,000` | OT Controls Engineer + Founder |
| Facility Pilot Instrumentation / Sub-Metering & Commissioning Stipend | `$15,000` | `$25,000` | `$40,000` | Partner Facility Chief Engineer + Founder |
| Legal (IP Assignment Deed, Pilot MSA, Liability Insurance, Patent/Trade-Secret Review) | `$15,000` | `$5,000` | `$20,000` | External Deep-Tech Counsel |
| Founder Operating & Travel (On-Site Commissioning & Customer Discovery) | `$7,500` | `$7,500` | `$15,000` | Swapnil Kumar Singh (Founder) |
| **Total 12-Month Validation Budget** | **`$90,500`** | **`$94,500`** | **`$185,000`** | — |

### Phase-by-Phase Schedule, Measurable Acceptance Criteria & Explicit Stop Gates

| Phase & Window | Concrete Deliverables | Named Owner | Pass Acceptance Criteria | Hard Stop / Pivot Condition |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 1: Freeze & Audit Pack** *(Completed `v0.5.0`, Months 0–1)* | Frozen `v0.5.0` PyPI + GitHub Release (`1c165cb`), full 27-module maturity matrix, raw reproduction logs, financial reconciliation, IP assignment deed. | Founder + Legal | Clean `pip install periastra-coolops==0.5.0` passes `16/16` pillars & `22/22` tests; clean IP chain of title signed. | Unreproducible benchmarks or encumbered IP -> **STOP**. |
| **Phase 2: External Independent Review + P0 Fixes** *(Months 1–3)* | External thermal/CFD engineer audits `v0.5.0`, reproduces all benchmarks independently; close P0 low-ΔP leak interlock (`Audit Finding #2`) & channel laminar `Re_ch` fix (`Audit Finding #1`); sign 1st instrumented facility data/shadow MOU. | External Reviewer + Founder | Written external report confirms numerical soundness & documents error bounds; ≥ 1 real instrumented DLC facility agreement signed. | External reviewer finds unfixable physical flaw OR `0` facility partners by Month 3 -> **STOP**. |
| **Phase 3: Real-Facility Calibration & Blind Test** *(Months 4–6)* | Collect 8–12 weeks synchronized 12-channel telemetry (IT, rack, CDU, plant, ambient, tariffs); freeze calibration on Window A; external reviewer runs blind chronological test on Window B. | Partner Operator + External Reviewer + Founder | Blind physical worst-case `T_j`/`T_hbm` error `< 2.5 °C`, blind facility power RMSE `< 2.5%`, `≥ 99%` telemetry availability, clean OOD refusal. | Model fails blind physical telemetry -> **STOP control rollout**, revise physics. |
| **Phase 4: Read-Only Shadow Mode → Controlled Trial** *(Months 7–9)* | Deploy read-only shadow mode on live OT telemetry (zero writes); execute physical fault-injection tests (pump trip, stuck valve, low-ΔP leak, stale comm, OOD) on test stand/BMS; obtain written operator approval for restricted `±1.5 °C` trial on 1 subsystem. | OT Engineer + Facility Chief Engineer | `100%` fault detection & safe BMS handoff; `0` CoolOps-induced limit violations; signed operator safety case. | Any unsafe control action or failed hardware fallback -> **STOP**. |
| **Phase 5: Independent IPMVP M&V & Paid Conversion** *(Months 10–12)* | Run matched/switchback ON/OFF IPMVP Option B/C trial vs. facility's competent weather-reset BMS; external reviewer certifies normalized energy savings & MFU; convert pilot to paid annual contract. | External Reviewer + Founder | `5–10%` normalized cooling-energy savings (`95% CI > 0%` above meter uncertainty, adjusted transparently if headroom differs), `0%` MFU loss, `≥ 1` paying customer. | Savings inside measurement noise or zero willingness to pay -> **STOP / PIVOT**. |
| **Phase 6: Repeatability & Paid Pilots** *(Months 13–18)* | Build production BACnet/Modbus/Redfish connectors + TLS/RBAC + persistent audit DB; deploy at Site #2 (different GPU/CDU/chiller) led by OT engineer without founder code rewrites; execute 3 paid pilots (`$25k–$45k`) → ≥ 2 annual SaaS contracts (`$900/rack-yr`). | OT Engineer + Founder | Site #2 commissioned in `≤ 5` engineering days without source forks; `≥ 2` recurring annual contracts; `≥ 80%` SaaS gross margin. | Requires bespoke founder rebuild per site -> **Reclassify as consultancy or STOP**. |
| **Phase 7: Investment & Scale-Up Review** *(Months 19–24)* | Assemble full 10-part formal investment data room (external review, real-facility M&V report, safety case, signed customer contracts, ARR/margins, hiring plan) targeting `5–10` paying facilities. | Founder + Investors | Verified recurring ARR + multi-site repeatability. | — |

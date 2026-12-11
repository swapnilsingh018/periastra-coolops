# Periastra Labs — Point-by-Point Response to Investor Technical Challenge (`v0.5.0`)

**To:** Technical & Investment Review Committee  
**From:** Swapnil Kumar Singh, Periastra Labs  
**Software Release:** `periastra-coolops v0.5.0` (Apache-2.0, zero external runtime dependencies)

We accept the central premise of your challenge without qualification: **a simulation is not an operating data centre, numerical parity is not physical validation, and calculated savings are not realized customer revenue.** Rather than defending earlier marketing language, we froze release `v0.5.0` to eliminate every website-vs-repository discrepancy, implement every technical transparency, uncertainty, worst-case blind testing, IPMVP M&V, and 11-mode safety requirement in runnable code, and state candidly what is verified today versus what remains pending a physical facility partner.

---

## Point-by-Point Audit Matrix (Sections 1–11)

| Challenge Section | What Exists & Is Reproducible in `v0.5.0` Today | Primary Artifact / Code | Honest Remaining Gap (Not Claimed) |
| :--- | :--- | :--- | :--- |
| **1. Establish What Actually Exists** | Frozen `v0.5.0` source, exact commit/environment provenance in `diligence_audit_report.json`, full governing equations, equipment bounds, known unvalidated regimes, and reconciled website-vs-repo table. | [`docs/MODEL_SPECIFICATION.md`](./MODEL_SPECIFICATION.md), [`docs/REPRODUCIBILITY.md`](./REPRODUCIBILITY.md), `periastra-coolops diligence-audit` | Independent third-party engineer code/physics audit to be scheduled in Months 0–3. |
| **2. Validate Against a Real Facility** | Built 12-channel real-facility CSV telemetry ingestion (`FacilityTelemetryRecord`), timestamp/range/alarm QA auditor (`audit_telemetry_quality`), and 14-day blind chronological pilot protocol. | `periastra_coolops/uncertainty.py`, [`docs/COMMERCIAL_PILOT_PROTOCOL.md`](./COMMERCIAL_PILOT_PROTOCOL.md) | **Zero real operating facility measurements yet.** Securing first instrumented DLC partner is Priority #1 (Months 0–3). |
| **3. Prove Engineering Credibility & Blind Worst-Case Testing** | Implemented strict chronological blind out-of-sample test (72h Spring calibration → unseen 72h July heatwave with unseen fouling drift, TIM aging, workload steps & unmodeled structural bias). Reports MAE, RMSE, P95, P99 & **MAX worst-case error** (`T_j max = 1.735 °C`, `T_HBM max = 1.419 °C`, `P_fac max = 2.415%`). Also caught & fixed a genuine bug where calibrated `r_cond_delta` was omitted from `optimize_single_hour()` (reducing drifted N+1 breaches from `50` to **`0`**). Added explicit `REFUSE_RECOMMENDATION` OOD abstention gate. | `periastra_coolops/uncertainty.py`, `periastra_coolops/optimizer.py`, `periastra_coolops/cfd_ns.py`, `periastra_coolops/cfd3d.py` | Blind test in `v0.5.0` is synthetic-drift stress testing; physical blind test requires real partner telemetry (Months 4–6). |
| **4. Prove Realistic Economics (IPMVP M&V)** | Replaced strawman-only framing with an 8,760-hour **Realistic Modern Weather-Reset DCIM Baseline (`24–28.5 °C`)** + separated Software-Only (zero CapEx) from TES Retrofit + deducted demand charges (`$18/kW-mo`), water + chemical treatment (`$3.35/m³`), SaaS (`$900/rack-yr`), amortized commissioning (`$50k/yr`), and pump/valve wear (`$320/rack-yr`) + propagated `±1.5%` meter uncertainty (`95% IPMVP CI`). Software-Only delivers **`8.91%` (`95% CI [6.93%, 10.88%]`)** normalized cooling energy savings and **`$1,261,885/yr`** net customer profit (within the 5–10% challenge band) with `0.0%` MFU loss. | `periastra_coolops/economics_mv.py`, `diligence_audit_report.json` | Still a **simulated** economic model until verified via randomized ON/OFF IPMVP Option B/C metering at a live facility (Months 7–12). |
| **5. Prove Industrial Safety** | Hardcoded **`READ_ONLY_ADVISORY`** as default authority (`write_permitted = False`). Added `IndustrialSafetyGuard` keeping existing BMS/PLC strictly authoritative, requiring explicit operator approval token + `±1.5 °C` authority bound + `0.8 °C/step` slew limit for bounded supervisory mode, and passing automated fault-injection across **all 11 investor-mandated failure modes (`12/12` pass)**. | `periastra_coolops/safety_suite.py`, [`docs/SAFETY_ARCHITECTURE.md`](./SAFETY_ARCHITECTURE.md) | Software fault-injection proves logic integrity, **not** zero field operational risk; physical BMS/CDU interlock testing is mandatory before any write permissions. |
| **6. Competitive Advantage** | Documented direct technical comparison against OEM DCIM & black-box ML controllers (coupled CMOS/HBM4 + 180 s N+1 RK2 + OOD refusal + multi-OEM Redfish/BACnet + ≤ 5-day onboarding). | [`docs/COMMERCIAL_PILOT_PROTOCOL.md`](./COMMERCIAL_PILOT_PROTOCOL.md) | Defensibility of empirical fouling/TIM dataset compounds only after multi-site physical deployments. |
| **7. Product vs. Consultancy & IP** | Pure-stdlib containerized product architecture, zero external dependencies, declarative site configs, 100% clean founder-authored IP chain of title, Apache-2.0 open-core / proprietary enterprise boundary, anti-consultancy MSA clauses. | [`docs/COMMERCIAL_PILOT_PROTOCOL.md`](./COMMERCIAL_PILOT_PROTOCOL.md), `LICENSE` | Non-founder commissioning repeatability must be demonstrated at Sites 2–3 (Months 13–18). |
| **8. Commercial Customer Demand** | Candid baseline: **0 paying customers today.** Defined 15–20 target operator pipeline, paid pilot structure (`$25k–$45k` 90-day pilot, no free pilots as commercial proof), `$900/rack-yr` SaaS unit economics. | [`docs/COMMERCIAL_PILOT_PROTOCOL.md`](./COMMERCIAL_PILOT_PROTOCOL.md) | Commercial willingness-to-pay is unproven until paid pilot contracts are signed. |
| **9–11. 24-Month Milestones & Stop Criteria** | Accepted the 5-phase pass/fail milestone framework and explicit stop criteria verbatim — no feature expansion before proving real-facility accuracy, measurable net savings, operational safety, and repeatable paid adoption. | [`docs/COMMERCIAL_PILOT_PROTOCOL.md`](./COMMERCIAL_PILOT_PROTOCOL.md) | Execution begins upon securing Month 0–3 independent code review and first facility partner. |

---

## Immediate Verification Command for the Review Committee

```bash
pip install --no-deps .
python -m unittest discover -s tests -v
periastra-coolops validate --out validation_report.json
periastra-coolops diligence-audit --out diligence_audit_report.json
```

If any metric in `diligence_audit_report.json` or `validation_report.json` cannot be reproduced identically on your independent machine, we will withdraw the corresponding claim immediately.

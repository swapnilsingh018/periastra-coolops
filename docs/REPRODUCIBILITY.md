# Periastra CoolOps — Frozen Release & Reproducibility Dossier (`v0.5.0`)

**Package:** `periastra-coolops`  
**Release Version:** `0.5.0` (Tag `v0.5.0`, Apache-2.0 License)  
**Runtime Dependencies:** Zero (`Python >= 3.10` standard library only, exact `float64`)  
**Repository:** `https://github.com/swapnilsingh018/periastra-coolops`

---

## 1. Evidence Classification & Website Reconciliation Policy

Every published number across the repository and `https://www.swapnilsingh.co.in/coolops.html` is classified into one of three strict tiers:

| Evidence Tier | Meaning | Examples in `v0.5.0` |
| :--- | :--- | :--- |
| **`NUMERICAL_CONSERVATION_AND_CFD`** | Mathematically verified conservation laws, mesh convergence (Roache GCI), watertight CAD metrology, and independent NS/FVM cross-validation executed on local CPU. | 1st-Law `< 1e-15`, 2D MAC NS `‖∇·u‖ = 3.64e-14`, NS GCI `0.984%`, 3D CHT GCI `0.037%`, 149-solid & 120-solid watertight CAD (`0` non-manifold edges), `15/15` validation pillars, `20/20` unit tests. |
| **`SIMULATION_PROJECTED`** | Outputs of deterministic 8,760-hour facility/economic models, blind chronological synthetic drift tests, and software fault-injection suites. **Not physical measurements or realized customer savings.** | Realistic Weather-Reset DCIM baseline comparison (`8.91% ± 1.98%` cooling energy savings, `$1.26M/yr` net customer profit after `$538k/yr` TCO), Blind OOS `1.735 °C` max `T_j` error, `12/12` safety fault-injection. |
| **`INDEPENDENT_PHYSICAL_MEASUREMENT`** | Measured telemetry from an operating third-party liquid-cooled AI facility or instrumented test loop. | **`PENDING_FACILITY_PARTNER` — Zero physical facility measurements are claimed in `v0.5.0`.** |

### Website vs. Repository Discrepancy Reconciliation
Prior website drafts foregrounded the legacy `22 °C` constant-chilled-water baseline (`$2.29M–$5.61M/yr` gross facility delta including TES arbitrage) without prominently separating (a) a realistic modern weather-reset DCIM baseline, (b) software-only vs. TES-CapEx savings, and (c) full SaaS + wear + commissioning TCO. As of `v0.5.0`, both the repository and `coolops.html` report the **exact same reconciled table** generated directly by `periastra-coolops diligence-audit`:

| Comparison Scenario (400-Rack GB200 NVL72, ERCOT West TX, 8,760h, Simulated) | Normalized Cooling Energy Savings (95% IPMVP CI) | Gross Utility Savings / yr | Full TCO (SaaS + Wear + Comm. + TES Amort.) | Net Customer Profit / yr | MFU Loss | N+1 Fail Hours |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **CoolOps Software-Only (Zero TES CapEx) vs. Modern Weather-Reset DCIM (`24–28.5 °C`)** | **`8.91%` (`[6.93%, 10.88%]`)** | `$1,799,885` | `$538,000` | **`$1,261,885`** | `0.0%` | `4,213 → 0` |
| CoolOps + TES Retrofit vs. Modern Weather-Reset DCIM | `8.40%` (`[6.42%, 10.37%]`) | `$2,206,160` | `$909,429` | `$1,296,731` | `0.0%` | `4,213 → 0` |
| CoolOps Software-Only vs. Legacy Static `22 °C` Chilled | `20.22%` (`[18.25%, 22.20%]`) | `$2,137,803` | `$538,000` | `$1,599,803` | `0.0%` | `0 → 0` |
| CoolOps + TES Retrofit vs. Legacy Static `22 °C` Chilled | `19.78%` (`[17.80%, 21.75%]`) | `$2,544,078` | `$909,429` | `$1,634,649` | `0.0%` | `0 → 0` |

*Note on Water & Demand Charges:* Every row includes electricity demand charges (`$18/kW-mo` peak), evaporative water + chemical treatment (`$3.35/m³`), silicon leakage + HBM4 refresh energy, SaaS license (`$900/rack-yr`), amortized commissioning (`$50,000/yr`), and incremental pump/valve wear (`$320/rack-yr`).

---

## 2. Reference Hardware & Software Environment

All `v0.5.0` reports (`validation_report.json`, `diligence_audit_report.json`, `cad_validation_report.json`) were generated deterministically on standard commodity CPU hardware:
- **OS:** Windows 11 (x86_64) — also CI-tested on Ubuntu Linux (`ubuntu-latest`) via GitHub Actions across Python 3.10, 3.11, 3.12.
- **Interpreter:** CPython `3.14.0` (`float64` IEEE-754 deterministic arithmetic).
- **Dependencies:** Zero third-party Python packages required (`stdlib` only).
- **Compute Budget:** Single-core CPU; full 15-pillar validation completes in `< 12 s`; full Investor Diligence Audit (blind OOS + 11-mode safety + 8,760h IPMVP M&V) completes in `< 6 s`.

---

## 3. Exact Reproduction Commands

Any independent reviewer can reproduce every published number from a clean virtual environment:

```bash
# 1. Clone frozen tag v0.5.0
git clone https://github.com/swapnilsingh018/periastra-coolops.git
cd periastra-coolops
git checkout v0.5.0

# 2. Install editable or from wheel in a clean virtualenv (zero external deps)
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install --no-deps .

# 3. Verify version & exact unit test suite (20/20 tests)
periastra-coolops --version
python -m unittest discover -s tests -v

# 4. Reproduce all 15 Verification & Validation Pillars
periastra-coolops validate --out validation_report.json

# 5. Reproduce Investor Technical Diligence Audit (Provenance + Blind OOS + 11-Mode Safety + IPMVP M&V)
periastra-coolops diligence-audit --out diligence_audit_report.json

# 6. Reproduce 3D Watertight CAD + MAC-Grid NS-CFD + 3D CHT-FVM + Closed-Loop Stress Test
periastra-coolops cad-validate --out cad_validation_report.json
periastra-coolops export-cad --out-dir ./cad_exports
```

Every output JSON contains a canonical `SHA-256` certificate (`certificate.sha256`) computed over the deterministic payload (plus git commit hash, Python version, platform, and OS metadata in `diligence_audit_report.json`).

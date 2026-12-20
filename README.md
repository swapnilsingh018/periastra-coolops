# Periastra CoolOps (`v1.2.0` — 3D FVM-CHT Reverse-Engineered Physics, MGX V1.2 Twin, CoWoS Coupling, Fold CBF & Multi-Rack Pod MPC)

[![PyPI](https://img.shields.io/pypi/v/periastra-coolops.svg)](https://pypi.org/project/periastra-coolops/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-d49b54.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-1c1917.svg)](pyproject.toml)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20float64)-57bfa1.svg)](#install--run-tests)
[![Authority Mode](https://img.shields.io/badge/Default%20Mode-READ__ONLY__ADVISORY-26201a.svg)](#stage-1-exit-criteria-implemented)
[![Live Workbench](https://img.shields.io/badge/Live%20Twin-swapnilsingh.co.in%2Fcoolops.html-f4be57.svg)](https://www.swapnilsingh.co.in/coolops.html)

Zero-dependency, fail-closed liquid-cooling digital twin: **NVIDIA MGX V1.2 / VR_NVL144** STEP CAD-grounded 18-tray × 8-MQD03 hydraulic-thermal solver (`mgx_cad_twin.py`), 2.5D CoWoS-L lateral die↔HBM4 thermal cross-talk, analytical saddle-node Jacobian fold CBF (`physics.py`, `safety.py`), true post-trip Kirchhoff `N+1` CDU redistribution (`manifold.py`), separable TIM pump-out vs. microchannel fouling observer (`observer.py`), receding-horizon Pod MPC with buffer-tank TOU arbitrage (`pod_mpc.py`), sub-second AI burst solver (`transient_burst.py`), live TCP Modbus-TCP / Redfish wire pollers + loopback SIL CDU server & Prometheus `/metrics` (`collectors.py`), OpenFOAM `chtMultiRegionFoam` 30-pt LHS generator, Stage 3 zero-write `ShadowModeDaemon`, and hardened multi-threaded API server.

**[Launch the Live Interactive CoolOps Digital Twin →](https://www.swapnilsingh.co.in/coolops.html)**

> **Validation Scope:** `PHYSICAL_FACILITY_VALIDATED = False` · `DEFAULT_AUTHORITY_MODE = "READ_ONLY_ADVISORY"`.
> All validation results in this package represent **computational software simulations** and literature correlation checks. Physical GPU leakage measurements, cold-plate test-rig validation, and live datacenter shadow telemetry are gated on **Stages 3–7**.

## Stage 1 Exit Criteria Implemented
1. **10-Fault Diagnosis Battery (`diagnostics.py`):** 0/10 injected faults rated `HEALTHY`; explicitly names `COOLANT_FLOW_LOSS` (10%/20%), `STUCK_SENSOR`, `PRESSURE_UNIT_OR_SCALE_FAULT`, `HEAVY_FOULING_OR_BLOCKAGE`, `SENSOR_BIAS_OR_THERMAL_DRIFT`, `COOLANT_LEAK_OR_BYPASS`, `CDU_PUMP_TRIP_OR_MAJOR_FLOW_LOSS`, `STUCK_VALVE_OR_ACTUATOR`, `STALE_TELEMETRY_TIMEOUT`, and `ENERGY_BALANCE_MISMATCH`.
2. **Missing-Value Resilient Calibration (`validation.py`, `calibration.py`):** Tolerates up to 50% missing on any single channel without crashing or silently inventing values (`imputed_count = 0`), reports exact dropped counts per channel, and raises `MissingChannelError` at >50% / 100% missing.
3. **Strict Unit & Bounds Rejection (`validation.py`):** Rejects °F, bar, Pa, 300 °C spikes, and missing measured columns 100% of the time, naming the exact channel.
4. **Calibrated-Drift Refusal Gate (`safety.py`):** Incorporates calibrated `r_cond_delta` and bias; allows ≥90% of nominal hours within 3σ, refuses 100% after a +5 °C bias, and never returns `RELIABLE` without a live fresh sample.
5. **Hardened API & 600-Request Fuzzer (`server.py`):** Mandatory Bearer auth (`401`) on all compute endpoints, body limit (`413`), compute budgets, `429` backpressure, 0 server errors and 0 `2xx` responses on invalid bodies across 600+ fuzzed requests.
6. **Concurrent Load (`server.py`):** `ThreadingHTTPServer` achieves P99 latency `< 200 ms` with 0 failures at 20 concurrent clients.
7. **Control Slew & Live Dew-Point Bounds (`psychrometrics.py`, `optimizer.py`):** 0 hour-to-hour jumps above slew limit over 8,760 h; supply temperature never within 2.0 °C of live Magnus–Tetens dew point.
8. **Cryptographic Write Path & Read-Back (`ot_security.py`):** Rejects raw strings, forged HMACs, expired tokens, replayed nonces (SQLite WAL), and wrong sites; verifies every accepted write by actuator read-back with instant rollback on mismatch.
9. **Independent-Plant 200-Facility Monte Carlo (`stress_suite.py`):** 0 overheating hours across 200 random facilities.
10. **Constant Provenance & Pillars A–D (`provenance.py`, `benchmark_schema.py`, `optimizer.py`, `safety.py`):** Explicit silicon leakage sensitivity ranges, Slurm/Kubernetes thermal headroom feed, CBF safe-set filter, and anonymized open-benchmark schema.

## Install & Run Tests
```bash
pip install periastra-coolops

# Or from source:
PYTHONPATH=periastra-coolops python -m unittest discover -s periastra-coolops/tests -v
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli stage1-gate
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli mgx-twin --topology z_type --fluid pg25
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli pod-mpc --racks 8 --topology z_type --hours 4
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli burst-check --preset allreduce_spike
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli sil-pod-demo --polls 5
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli openfoam-manifest
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli openfoam-export-batch --out-dir ./stage2b_openfoam_bundle
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli shadow-deploy-kit --out-dir ./stage3_shadow_kit --site-id SITE_ALPHA_01
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli stage2-pid-compare
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli safety-case
PYTHONPATH=periastra-coolops python -m periastra_coolops.cli provenance
```

## Verified Computational Gate Ledger (Dec 2026 · Simulated / Literature Only)
- **Unit & Stress Suite:** `49/49` tests passing (`0` failures); **NVIDIA MGX V1.2 / VR_NVL144** STEP CAD digital twin (`mgx_cad_twin.py`), CoWoS-L lateral cross-talk (`physics.py`), analytical saddle-node fold CBF (`safety.py`), true post-trip Kirchhoff `N+1` redistribution (`manifold.py`), separable TIM vs. fouling observer (`observer.py`), buffer-tank TOU arbitrage in `pod_mpc.py`, exact `0.0000 °C` 120 s steady-state equilibrium invariance in `transient_burst.py`, and 40-thread live Modbus/HTTP loopback Collectors (`P50 3.85 ms` / `8.69 ms`).
- **Stage 1–6 SIL Gates & Pillars A–E:** `0/10` injected faults rated `HEALTHY`; `0` slew & `0` dew-point breaches across `8,760 h`; `0` `5xx` & `0` `2xx` on `620` fuzzed invalid API calls; P99 `<200 ms` at `20` concurrent clients; `0` overheating hours & `99.04%` no-recovery 180 s pump-trip survival across `200` independent facilities; Tuckerman–Pease (`6.41%`/`0.63%`) & Qu–Mudawar (`29.83%`) via product code; `94.0%` empirical 95%-conformal coverage; frozen 30-pt LHS OpenFOAM case generator + batch runner (`Dockerfile.openfoam` + 3-grid Roache GCI) + 2D FVM CHT; closed-loop PI baseline; read-only Modbus-TCP/Redfish adapters; zero-write Stage 3 `ShadowModeDaemon` + Docker/systemd deploy kit; `10/10` Stage 6 SIL failover drills (`<10 ms` rollback) + SHA-256 safety-case dossier; Pillar E federated 14-day empirical-Bayes fleet prior.
- **Automated GitHub Mirror & PyPI Distribution:** Managed via `.github/workflows/publish-coolops.yml` (runs all 34 tests, builds wheel/sdist via `build_dist.py`, mirrors `periastra-coolops/` to `github.com/swapnilsingh018/periastra-coolops`, and publishes to PyPI via Trusted Publisher OIDC or `PYPI_API_TOKEN`) or locally via `.\periastra-coolops\release_coolops.ps1 -PushGitHub -PublishPyPI`.
- **Remaining Physical Validation Gates (Stages 2b–7):** External 3D OpenFOAM execution on the frozen 30-point manifest, real GPU leakage-vs-T measurement, physical cold-plate test rig, and 30-day read-only data-center shadow telemetry (`PHYSICAL_FACILITY_VALIDATED` remains `False`).

---

## Periastra Labs Open-Core Ecosystem
- **[`periastra-rlvr`](https://github.com/swapnilsingh018/periastra-rlvr)** — Anti-reward-hacking physics & industrial RLVR verification engine (`pip install periastra-rlvr`)
- **[`periastra-pnn`](https://github.com/swapnilsingh018/periastra-pnn)** — Flux-exact certified hybrid physics neural networks with hard conservation projection & conformal bounds
- **[`thecosmologicalphysicist`](https://github.com/swapnilsingh018/thecosmologicalphysicist)** — 57 interactive verified physics workbenches & C++17/OpenFOAM `thermal-twin` ([swapnilsingh.co.in](https://www.swapnilsingh.co.in/))

# Changelog

## v0.2.0 — 2026-12-12
- **ASHRAE PG25 & IAPWS-95 Thermophysics (`thermophysics.py`):** Added temperature-dependent `rho(T), cp(T), mu(T), k(T), Pr(T)` for 25% propylene glycol (PG25, default on modern DLC racks) and DI water, Magnus–Tetens psychrometric dew-point condensation guard (`T_sup >= T_dew + 2.0 °C`), Haaland friction factor, Gnielinski microchannel convection, AHRI 550/590 part-load VFD chiller COP, evaporative cooling-tower WUE water accounting, and Gouy–Stodola Second-Law entropy generation (`S_gen > 0`).
- **Multi-Vendor Hardware Catalog (`hardware.py`):** Added **AMD Instinct MI355X DLC** (`140 kW` rack, `amd_mi355x_dlc`), manifold pressure-drop ceilings (`max_dp_kpa`), thermal slew-rate bounds (`max_slew_c_per_hr`), and `default_coolant="pg25"` across all 4 platforms.
- **24-Hour Receding-Horizon Bellman DP MPC (`mpc.py`):** Implemented true Dynamic Programming optimization over TES state-of-charge bins with monthly peak-demand ratchet shaving, thermal slew-rate clamping, dew-point safety, per-hour `power_cap_profile`, and 180 s N+1 certification.
- **BMS Telemetry Calibration & Read-Only Shadow-Mode Pilot (`calibration.py`):** Added BMS CSV & EnergyPlus `.epw` parsers, damped Gauss–Newton System Identification recovering hidden cold-plate fouling and TIM wear (`r_cond_delta`) with predictive Days-to-Thermal-Wall, and read-only Shadow-Mode Pilot replay.
- **Heterogeneous Fleet Straggler Prevention (`fleet.py`):** Added multi-CDU cluster optimizer eliminating synchronous all-reduce GPU training stragglers (`min_r MFU_r`) across unevenly fouled CDUs.
- **Industrial Control Plane & Hash-Chained Ledger (`protocols.py`, `server.py`):** Added DMTF Redfish `ThermalEquipment/CDUs` parser + PATCH generator, Modbus TCP holding-register mapping (`40001–40005`), fail-closed `SafetySupervisor`, append-only hash-chained SHA-256 `ChainedAuditLedger`, Prometheus `/metrics`, and 5 new REST endpoints (`/v1/validate`, `/v1/mpc-24h`, `/v1/fleet-optimize`, `/v1/calibrate`, `/v1/redfish-step`).
- **10-Pillar Published-Standard Validation & CFO HTML Audit Reports (`validation.py`, `reporting.py`):** Added automated 10-pillar verification suite (`periastra-coolops validate`), boardroom HTML executive audit generator (`--html-report`), and WUE water savings + 5-year IRR% in `financials.py`.

## v0.1.0 — 2026-12-11
- Initial release of **Periastra CoolOps** (`periastra-coolops`).
- Coupled damped-Newton physics engine: CMOS exponential silicon leakage + JEDEC HBM4 `2^(dT/10)` refresh + turbulent Gnielinski cold-plate CHT (`Nu ~ Re^0.8`) + Darcy–Weisbach hydraulics + cubic pump affinity + hybrid dry-cooler economizer & complete chiller plant COP.
- Exact 2nd-order Heun (RK2) 180-second N+1 CDU pump-trip and chiller-loss transient failover ODE solver with integral First-Law energy balance closure.
- Three production/next-gen liquid-cooled GPU rack platforms (`gb200_nvl72`, `h200_hgx`, `rubin_ultra_180`) and four global 8,760-hour climate + TOU electricity hubs (`ercot_west_tx`, `pjm_ashburn_va`, `eu_frankfurt_de`, `apac_singapore`).
- Four-strategy optimizer (`legacy_chilled`, `ashrae_warm_rule`, `greedy_pue_ml`, `periastra_coolops_mpc`) with Thermal Energy Storage (TES) chilled-water TOU arbitrage, campus P&L / 5-year NPV / CO2e analyzer, canonical SHA-256 receipts, CLI, and localhost REST worker.

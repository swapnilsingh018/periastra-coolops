# Changelog

## v0.1.0 — 2026-12-11
- Initial release of **Periastra CoolOps** (`periastra-coolops`).
- Coupled damped-Newton physics engine: CMOS exponential silicon leakage + JEDEC HBM4 `2^(dT/10)` refresh + turbulent Gnielinski cold-plate CHT (`Nu ~ Re^0.8`) + Darcy–Weisbach hydraulics + cubic pump affinity + hybrid dry-cooler economizer & complete chiller plant COP.
- Exact 2nd-order Heun (RK2) 180-second N+1 CDU pump-trip and chiller-loss transient failover ODE solver with integral First-Law energy balance closure.
- Three production/next-gen liquid-cooled GPU rack platforms (`gb200_nvl72`, `h200_hgx`, `rubin_ultra_180`) and four global 8,760-hour climate + TOU electricity hubs (`ercot_west_tx`, `pjm_ashburn_va`, `eu_frankfurt_de`, `apac_singapore`).
- Four-strategy optimizer (`legacy_chilled`, `ashrae_warm_rule`, `greedy_pue_ml`, `periastra_coolops_mpc`) with Thermal Energy Storage (TES) chilled-water TOU arbitrage, campus P&L / 5-year NPV / CO2e analyzer, canonical SHA-256 receipts, CLI, and localhost REST worker.

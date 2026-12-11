"""Example: Export watertight GB200 CAD, run 3D CHT-FVM + GCI + 18-tray manifold + 6-software benchmark."""

from __future__ import annotations

from periastra_coolops import (
    export_full_cad_package,
    run_3grid_gci_study,
    run_software_comparison_benchmark,
    solve_rack_manifold_hydraulics,
    validate_coolops_against_3d_cht,
)

if __name__ == "__main__":
    cad = export_full_cad_package("cad_exports")
    gci = run_3grid_gci_study()
    hyd = solve_rack_manifold_hydraulics()
    val3d = validate_coolops_against_3d_cht()
    sw = run_software_comparison_benchmark(hours=720, val3d_summary=val3d)
    kf = sw["key_findings"]

    print("=== Periastra CoolOps v0.3.0: 3D CAD, CHT-FVM & 6-Software Validation ===")
    print(f"CAD Cold Plate Solids : {cad['coldplate_parts']} (watertight={cad['coldplate_watertight_all']})")
    print(f"CAD Rack+CDU+TES      : {cad['rack_cdu_parts']} (watertight={cad['rack_cdu_watertight_all']})")
    print(f"Roache 3-Grid GCI     : {gci['gci_fine_pct']}% (fine peak T_j={gci['fine_solution']['t_j_max_c']} C)")
    print(f"18-Tray Manifold dP   : {hyd['total_rack_dp_kpa']} kPa (maldist={hyd['flow_maldistribution_pct']}%)")
    print(f"3D FVM vs CoolOps MAE : {val3d['mae_t_j_c']} C (T_ret MAE={val3d['mae_t_ret_c']} C, R^2={val3d['r2_t_j']})")
    print(f"Speedup vs 3D FVM     : {val3d['speedup_factor_vs_3d_fvm']:,.1f}x ({val3d['mean_coolops_ms']} ms vs {val3d['mean_3d_fvm_ms']} ms)")
    print(f"Savings vs Legacy DCIM: ${kf['savings_vs_legacy_dcim_usd_yr']:,.0f} / yr")
    print(f"Savings vs HVAC MPC   : ${kf['savings_vs_hvac_plant_only_mpc_usd_yr']:,.0f} / yr (HVAC N+1 fails: {kf['hvac_plant_only_mpc_n1_fail_hrs_yr']:,.0f} -> 0 hr)")
    print(f"Savings vs PUE-ML     : ${kf['savings_vs_greedy_pue_ml_usd_yr']:,.0f} / yr")

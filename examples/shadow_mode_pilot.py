"""Enterprise Read-Only Shadow-Mode Pilot & Telemetry Calibration Example.

Demonstrates the zero-risk enterprise deployment workflow:
  1. Ingests 48 hours of noisy BMS telemetry from a fouled 400-rack GB200 NVL72 campus.
  2. Identifies hidden cold-plate biofouling & TIM degradation via damped Gauss-Newton.
  3. Replays Periastra CoolOps 24h Bellman DP MPC in read-only Shadow Mode.
  4. Verifies the cryptographic SHA-256 pilot ROI certificate.
"""

from periastra_coolops import (
    generate_realistic_bms_telemetry,
    generate_year_profile,
    get_rack_platform,
    run_shadow_mode_replay,
    verify_certificate,
)


def main() -> None:
    rack = get_rack_platform("gb200_nvl72")
    summer_48h = generate_year_profile("ercot_west_tx", n_hours=4848)[4800:4848]

    # Simulate realistic operator BMS telemetry with hidden 28% cold-plate biofouling & +0.0022 K/W TIM wear
    telemetry = generate_realistic_bms_telemetry(
        rack,
        summer_48h,
        true_fouling=0.28,
        true_r_cond_delta=0.0022,
        baseline_t_sup_c=22.0,
        coolant="pg25",
    )

    report = run_shadow_mode_replay(rack, telemetry, n_racks=400, coolant="pg25")
    cal = report["calibration"]
    roi = report["shadow_roi"]
    valid, _, _ = verify_certificate(report["certificate"])

    print("=== Periastra CoolOps Read-Only Shadow-Mode Pilot ===")
    print(f"Identified Cold-Plate Fouling : {cal['identified_fouling']*100:.2f}% (true: 28.00%)")
    print(f"Identified TIM Delta R_cond   : {cal['identified_r_cond_delta_k_w']:.6f} K/W (true: 0.002200)")
    print(f"Calibration Junction RMSE     : {cal['rmse_t_j_c']:.3f} C | Days to Wall: {cal['predicted_days_to_thermal_wall']} d")
    print(f"Annualized Power Savings      : ${roi['annualized_total_power_savings_usd']:,.0f} / yr (400 racks)")
    print(f"Peak Campus Demand Shaved     : {roi['baseline_peak_campus_mw']} MW -> {roi['coolops_peak_campus_mw']} MW")
    print(f"N+1 Pump-Trip Failure Hours   : {roi['coolops_n1_fail_hours']} (CoolOps)")
    print(f"Max Thermal Slew Rate         : {roi['max_slew_c_per_hr']:.2f} C/hr (limit: 2.00 C/hr)")
    print(f"SHA-256 Certificate Valid     : {valid} ({report['certificate']['sha256'][:16]}...)")


if __name__ == "__main__":
    main()

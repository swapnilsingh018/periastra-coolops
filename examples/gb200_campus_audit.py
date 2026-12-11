"""Quickstart: Run a 4-strategy full-year AI Data Center audit for a 400-rack (~50 MW) GB200 NVL72 campus."""

from periastra_coolops import run_campus_audit, verify_certificate


def main() -> None:
    report = run_campus_audit(
        rack_id="gb200_nvl72",
        hub_id="ercot_west_tx",
        n_racks=400,
        fouling=0.15,
        n_hours=8760,
    )
    roi = report["executive_roi"]
    ok, _, _ = verify_certificate(report["audit_certificate"])
    print(f"Campus: 400 x GB200 NVL72 ({report['strategies']['periastra_coolops_mpc']['campus_annual']['campus_it_mw']} MW IT) | ERCOT West Texas")
    print(f"  Power Bill Savings vs Legacy : ${roi['power_bill_savings_vs_legacy_usd_yr']:,.0f} / yr")
    print(f"  Total Econ Savings vs Legacy : ${roi['total_economic_savings_vs_legacy_usd_yr']:,.0f} / yr")
    print(f"  Total Econ Savings vs Warm   : ${roi['total_economic_savings_vs_ashrae_warm_usd_yr']:,.0f} / yr")
    print(f"  Total Econ Savings vs PUE-ML : ${roi['total_economic_savings_vs_greedy_pue_ml_usd_yr']:,.0f} / yr")
    print(f"  5-Year Net Present Value     : ${roi['five_year_npv_usd']:,.0f} (Payback: {roi['simple_payback_months']} mo)")
    print(f"  N+1 Fail Hours (Warm / PUE-ML / Periastra): {roi['ashrae_warm_n1_fail_hours_yr']} / {roi['greedy_pue_ml_n1_fail_hours_yr']} / {roi['periastra_n1_fail_hours_yr']}")
    print(f"  SHA-256 Audit Certificate Verified: {ok}")
    assert ok


if __name__ == "__main__":
    main()

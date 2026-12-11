"""Quickstart: Compare 180-second N+1 CDU pump-trip survival under ASHRAE Warm-Water vs Periastra CoolOps."""

from periastra_coolops import get_rack_platform, optimize_single_hour, simulate_n1_fault_transient


def main() -> None:
    plat = get_rack_platform("gb200_nvl72")
    # Hot Texas afternoon: 38 C ambient, 24 C wet-bulb, $0.24/kWh peak TOU, 15% cold-plate fouling
    warm = optimize_single_hour(plat, t_amb_c=38.0, t_wb_c=24.0, elec_price_kwh=0.24, strategy="ashrae_warm_rule", fouling=0.15)
    peri = optimize_single_hour(plat, t_amb_c=38.0, t_wb_c=24.0, elec_price_kwh=0.24, strategy="periastra_coolops_mpc", fouling=0.15)

    f_warm = simulate_n1_fault_transient(plat, t_sup_c=warm.state.t_sup_c, flow_frac=warm.state.flow_frac, fouling=0.15)
    f_peri = simulate_n1_fault_transient(plat, t_sup_c=peri.state.t_sup_c, flow_frac=peri.state.flow_frac, fouling=0.15)

    print(f"ASHRAE Warm Rule (T_sup={warm.state.t_sup_c}C, flow={warm.state.flow_frac}x): "
          f"N+1 survived={f_warm.survived} | peak T_j={f_warm.peak_t_j_c}C | peak T_hbm={f_warm.peak_t_hbm_c}C | trip@{f_warm.first_violation_s}s")
    print(f"Periastra CoolOps (T_sup={peri.state.t_sup_c}C, flow={peri.state.flow_frac}x): "
          f"N+1 survived={f_peri.survived} | peak T_j={f_peri.peak_t_j_c}C | peak T_hbm={f_peri.peak_t_hbm_c}C | closure={f_peri.energy_closure_error:.2e}")
    assert f_peri.survived
    assert not f_warm.survived


if __name__ == "__main__":
    main()

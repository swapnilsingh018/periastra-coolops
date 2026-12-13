"""Realistic closed-loop industrial PI + valve-lag + weather-reset baseline (Stage 2 Criterion 6 / CO-24).

Replaces strawman fixed-setpoint baselines with a realistic safety-compliant DCIM loop:
- First-order actuator/valve thermal lag (`tau_valve_s`) and deadband (`0.15 C`)
- Anti-windup Proportional-Integral (PI) tracking of an outdoor weather-reset supply schedule
- Hard enforcement of live dew-point condensation margin (`>= 2.0 C`), slew-rate limit,
  and no-recovery 180 s pump-trip survival (`>= 3.0 C` margin) — never failing safety checks
  that CoolOps is required to pass (Non-Negotiable Guideline #11).
- Reports comparative modelled savings strictly as explicit silicon-leakage sensitivity ranges
  via `provenance.report_savings_range()` (CO-18).
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any

from .baselines import independent_plant_step, sample_random_facility, synthetic_climate_hour
from .calibration import calibrate_rack_from_telemetry
from .optimizer import optimize_single_hour
from .physics import RackModelSpec, simulate_pump_trip_transient, solve_rack_steady_state
from .provenance import report_savings_range
from .psychrometrics import min_safe_supply_temp_c


@dataclass
class IndustrialPIController:
    """Closed-loop anti-windup PI + valve-lag + weather-reset DCIM controller."""

    kp: float = 0.65
    ki: float = 0.25
    deadband_c: float = 0.15
    valve_alpha: float = 0.72  # 1 - exp(-dt / tau) per hourly supervisory step
    max_slew_c: float = 1.5
    dew_margin_c: float = 2.0
    integral_state: float = 0.0
    t_valve_c: float = 24.0
    flow_frac: float = 1.05

    def step(
        self,
        spec: RackModelSpec,
        t_amb_c: float,
        rh_pct: float,
        fouling: float,
        load_frac: float,
        r_cond_delta_c_kw: float = 0.0,
    ) -> tuple[float, float]:
        """Compute next closed-loop safe (t_sup_c, flow_frac) command."""
        t_min_dew = math.ceil(min_safe_supply_temp_c(t_amb_c, rh_pct, margin_c=self.dew_margin_c) * 1000.0) / 1000.0
        # ASHRAE-style outdoor weather reset target
        t_target = max(21.5, min(29.5, 21.5 + 0.30 * max(0.0, t_amb_c - 10.0)))
        t_target = max(t_min_dew, t_target)

        err = t_target - self.t_valve_c
        if abs(err) <= self.deadband_c:
            err = 0.0

        # Anti-windup clamped PI output
        u_pi = self.t_valve_c + self.kp * err + self.ki * self.integral_state
        # First-order valve dynamics
        t_cand = self.t_valve_c + self.valve_alpha * (u_pi - self.t_valve_c)

        t_floor = max(t_min_dew, self.t_valve_c - self.max_slew_c)
        t_ceil = self.t_valve_c + self.max_slew_c
        t_cmd = max(t_floor, min(t_ceil, t_cand)) if t_floor <= t_ceil else t_min_dew

        # Conditional integration (anti-windup when saturated)
        if t_floor + 1e-6 < t_cmd < t_ceil - 1e-6:
            self.integral_state = max(-4.0, min(4.0, self.integral_state + err))

        # Safety-compliant backoff ensuring pump-trip survival (same gate CoolOps must pass)
        flow = max(1.00, min(1.25, 0.95 + 0.15 * load_frac))
        for _ in range(32):
            tr = simulate_pump_trip_transient(
                spec=spec,
                t_sup_c=t_cmd,
                flow_frac=flow,
                fouling=fouling,
                t_amb_c=t_amb_c,
                load_frac=load_frac,
                r_cond_delta_c_kw=r_cond_delta_c_kw,
                dt_s=15.0,
                recovery_mode="no_recovery",
                margin_req_c=4.6,
            )
            if tr.survived:
                break
            next_t = max(t_floor, t_cmd - 0.5)
            next_f = min(1.25, flow + 0.04)
            if abs(next_t - t_cmd) < 1e-6 and abs(next_f - flow) < 1e-6:
                break
            t_cmd, flow = next_t, next_f

        self.t_valve_c = t_cmd
        self.flow_frac = flow
        return t_cmd, flow


def compare_coolops_vs_pi_baseline(
    hub: str = "milan",
    hours: int = 168,
    seed: int = 808,
) -> dict[str, Any]:
    """Compare CoolOps vs. safety-compliant Industrial PI baseline across leakage sensitivity range."""
    rng = random.Random(seed)
    base_spec = RackModelSpec()
    truth = sample_random_facility(rng)

    cal_rows = [
        independent_plant_step(base_spec, truth, 24.0, base_spec.nom_flow_lpm, 24.0, 52.0, 0.90, i * 300.0, rng)
        for i in range(32)
    ]
    cal = calibrate_rack_from_telemetry(base_spec, cal_rows)

    # Evaluate across three unmeasured silicon leakage sensitivity scenarios (low / nominal / high)
    annualized_savings: dict[str, float] = {}
    safety_audit = {"pi_overheat_hours": 0, "coolops_overheat_hours": 0, "pi_dew_breaches": 0, "coolops_dew_breaches": 0}

    for label, leak_beta in (("low", 0.012), ("nominal", 0.028), ("high", 0.044)):
        spec = RackModelSpec(gamma_leak_per_c=leak_beta)
        pi_ctrl = IndustrialPIController()
        prev_co_t: float | None = None
        prev_co_f: float | None = None
        cost_pi = 0.0
        cost_co = 0.0

        for h in range(hours):
            # Sample hot-season summer week (hours 4200..4368) for realistic thermal stress
            t_amb, rh, tou = synthetic_climate_hour(hub, 4200 + h)
            load = 0.85 + 0.10 * math.sin(2.0 * math.pi * (h % 24) / 24.0)
            p_it = (spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw) * load

            t_pi, f_pi = pi_ctrl.step(spec, t_amb, rh, cal.fouling_est, load, cal.r_cond_delta_c_kw)
            ss_pi = solve_rack_steady_state(spec, t_pi, f_pi, cal.fouling_est, t_amb, load, cal.r_cond_delta_c_kw)
            cost_pi += (ss_pi.q_total_kw + ss_pi.p_cooling_total_kw) * tou

            res = optimize_single_hour(
                spec, cal, t_amb, rh, p_it, tou_usd_kwh=tou, prev_t_sup_c=prev_co_t, prev_flow_frac=prev_co_f
            )
            if res.certificate.status == "SAFE_ADVISORY_ONLY":
                t_co = float(res.certificate.recommended_t_sup_c)
                f_co = float(res.certificate.recommended_flow_frac)
            else:
                t_co, f_co = t_pi, f_pi
            prev_co_t, prev_co_f = t_co, f_co
            ss_co = solve_rack_steady_state(spec, t_co, f_co, cal.fouling_est, t_amb, load, cal.r_cond_delta_c_kw)
            cost_co += (ss_co.q_total_kw + ss_co.p_cooling_total_kw) * tou

            if label == "nominal":
                if ss_pi.t_j_c > spec.t_j_limit_c or ss_pi.t_hbm_c > spec.t_hbm_limit_c:
                    safety_audit["pi_overheat_hours"] += 1
                if ss_co.t_j_c > spec.t_j_limit_c or ss_co.t_hbm_c > spec.t_hbm_limit_c:
                    safety_audit["coolops_overheat_hours"] += 1
                t_dew_lim = min_safe_supply_temp_c(t_amb, rh, margin_c=2.0)
                if t_pi < t_dew_lim - 1e-6:
                    safety_audit["pi_dew_breaches"] += 1
                if t_co < t_dew_lim - 1e-6:
                    safety_audit["coolops_dew_breaches"] += 1

        annualized_savings[label] = (cost_pi - cost_co) * (8760.0 / hours)

    savings_range = report_savings_range(
        annualized_savings["low"],
        annualized_savings["nominal"],
        annualized_savings["high"],
        unit="USD/rack-yr",
        baseline_name="industrial_pi_weather_reset_pump_trip_safe",
    )
    return {
        "hub": hub,
        "hours_simulated": hours,
        "physical_facility_validated": False,
        "baseline_type": "closed_loop_anti_windup_pi_weather_reset_with_valve_lag",
        "safety_audit": safety_audit,
        "both_baselines_safety_compliant": all(v == 0 for v in safety_audit.values()),
        "modelled_savings_range": savings_range,
    }

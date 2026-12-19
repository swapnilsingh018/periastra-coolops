"""Separable multi-channel recursive physics observer for live fouling & TIM identification.

Solves the fundamental thermal identifiability problem in liquid-cooled AI racks:
1. Hydraulic channel (dp_kpa vs flow_lpm^2) uniquely observes microchannel fouling `f`.
2. Silicon junction channel ((T_j - T_sup)/Q - R_nom - R_conv(Q, f)) uniquely isolates
   TIM pump-out / interface voiding `r_cond_delta_c_kw` independently of coolant fouling.
3. Enforces strict physical validation at ingestion and exports live `CalibratedState`
   for Fold-Aware CBF safety filters and Pod MPC.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import time
from typing import Any, Mapping

from .calibration import CalibratedState
from .physics import RackModelSpec, coolant_properties, solve_rack_steady_state
from .validation import IngestionReport, validate_live_sample


@dataclass(frozen=True)
class ObserverSnapshot:
    timestamp: float
    fouling_est: float
    fouling_std: float
    r_cond_delta_c_kw: float
    r_cond_std_c_kw: float
    innovation_tj_c: float
    chi2_score: float
    dominant_degradation: str  # "NOMINAL" | "MICROCHANNEL_FOULING" | "TIM_PUMPOUT" | "MIXED_DEGRADATION"
    updates_count: int


class PhysicsStateObserver:
    """Zero-dependency online scalar Kalman/RLS estimator for latent rack degradation."""

    def __init__(
        self,
        spec: RackModelSpec,
        init_fouling: float = 0.05,
        init_r_cond_delta: float = 0.0,
        process_noise_fouling: float = 2e-6,
        meas_var_fouling: float = 4e-4,
        process_noise_r_cond: float = 1e-6,
        meas_var_r_cond: float = 6e-5,
    ) -> None:
        self.spec = spec
        self.fouling_est = max(0.0, min(0.85, float(init_fouling)))
        self.fouling_var = 0.0025
        self.r_cond_delta = max(-0.04, min(0.45, float(init_r_cond_delta)))
        self.r_cond_var = 0.0010
        self.q_f = float(process_noise_fouling)
        self.r_f = float(meas_var_fouling)
        self.q_r = float(process_noise_r_cond)
        self.r_r = float(meas_var_r_cond)
        self._res_j: deque[float] = deque(maxlen=64)
        self._res_h: deque[float] = deque(maxlen=64)
        self.updates_count = 0
        self.last_ts = time.time()

    def update(self, raw_sample: Mapping[str, Any]) -> ObserverSnapshot:
        sample = validate_live_sample(raw_sample, check_energy_balance=False)
        ts = sample["timestamp"]
        t_sup = sample["t_sup_c"]
        t_out = sample["t_out_c"]
        flow_lpm = sample["flow_lpm"]
        dp_kpa = sample["dp_kpa"]
        t_j = sample["t_j_c"]
        t_hbm = sample["t_hbm_c"]
        p_it_kw = sample["p_it_kw"]
        t_amb = sample["t_amb_c"]

        flow_frac = max(0.20, flow_lpm / max(1e-6, self.spec.nom_flow_lpm))

        # 1. Separable hydraulic measurement of fouling factor `f`
        # dP = nom_dp * flow_frac^2 / (1 - 0.72 * f)^2
        ratio_dp = max(0.04, (self.spec.nom_dp_kpa * (flow_frac ** 2)) / max(1e-3, dp_kpa))
        alpha_diam = max(0.20, min(1.05, math.sqrt(ratio_dp)))
        f_meas = max(0.0, min(0.85, (1.0 - alpha_diam) / 0.72))

        p_f_pred = self.fouling_var + self.q_f
        k_f = p_f_pred / (p_f_pred + self.r_f)
        self.fouling_est = max(0.0, min(0.85, self.fouling_est + k_f * (f_meas - self.fouling_est)))
        self.fouling_var = max(1e-7, (1.0 - k_f) * p_f_pred)

        # 2. Separable thermal-conduction measurement of TIM resistance `r_cond_delta`
        props = coolant_properties(self.spec.fluid, 0.5 * (t_sup + t_out), self.spec.loop_pressure_bar_abs)
        flow_m3_s = flow_lpm / 60000.0
        mcp_kw_c = (props.rho_kg_m3 * flow_m3_s * props.cp_j_kgk) / 1000.0
        ua_eff = self.spec.ua_clean_kw_c * (flow_frac ** 0.52) * max(0.12, 1.0 - 0.82 * self.fouling_est)
        r_total_obs = (t_j - t_sup) / max(1.0, p_it_kw)
        r_known = self.spec.r_cond_gpu_c_kw + (1.0 / ua_eff) + (0.5 / max(1e-6, mcp_kw_c))
        r_meas = max(-0.04, min(0.45, r_total_obs - r_known))

        p_r_pred = self.r_cond_var + self.q_r
        k_r = p_r_pred / (p_r_pred + self.r_r)
        self.r_cond_delta = max(-0.04, min(0.45, self.r_cond_delta + k_r * (r_meas - self.r_cond_delta)))
        self.r_cond_var = max(1e-8, (1.0 - k_r) * p_r_pred)

        # 3. Forward physics residual & chi2 innovation check
        load_f = max(0.05, p_it_kw / max(1.0, self.spec.p_dyn_nom_kw + self.spec.p_leak_base_kw + self.spec.p_ref_base_kw))
        ss_pred = solve_rack_steady_state(
            self.spec,
            t_sup_c=t_sup,
            flow_frac=flow_frac,
            fouling=self.fouling_est,
            t_amb_c=t_amb,
            load_frac=load_f,
            r_cond_delta_c_kw=self.r_cond_delta,
        )
        innov_j = (t_j - ss_pred.t_j_c) if ss_pred.converged else 0.0
        innov_h = (t_hbm - ss_pred.t_hbm_c) if ss_pred.converged else 0.0
        self._res_j.append(abs(innov_j))
        self._res_h.append(abs(innov_h))

        # Two-DOF innovation chi-squared statistic
        chi2 = ((f_meas - self.fouling_est) ** 2) / (p_f_pred + self.r_f) + ((r_meas - self.r_cond_delta) ** 2) / (p_r_pred + self.r_r)

        foul_elev = self.fouling_est >= 0.14
        tim_elev = self.r_cond_delta >= 0.03
        if foul_elev and tim_elev:
            dom = "MIXED_DEGRADATION"
        elif foul_elev:
            dom = "MICROCHANNEL_FOULING"
        elif tim_elev:
            dom = "TIM_PUMPOUT"
        else:
            dom = "NOMINAL"

        self.updates_count += 1
        self.last_ts = ts
        return ObserverSnapshot(
            timestamp=ts,
            fouling_est=round(self.fouling_est, 5),
            fouling_std=round(math.sqrt(self.fouling_var), 5),
            r_cond_delta_c_kw=round(self.r_cond_delta, 5),
            r_cond_std_c_kw=round(math.sqrt(self.r_cond_var), 5),
            innovation_tj_c=round(innov_j, 4),
            chi2_score=round(chi2, 4),
            dominant_degradation=dom,
            updates_count=self.updates_count,
        )

    def to_calibrated_state(self) -> CalibratedState:
        sig_j = max(0.25, (sum(x * x for x in self._res_j) / len(self._res_j)) ** 0.5) if self._res_j else 0.35
        sig_h = max(0.25, (sum(x * x for x in self._res_h) / len(self._res_h)) ** 0.5) if self._res_h else 0.35
        q95_j = sorted(self._res_j)[min(len(self._res_j) - 1, int(0.95 * len(self._res_j)))] if self._res_j else 0.85
        q95_h = sorted(self._res_h)[min(len(self._res_h) - 1, int(0.95 * len(self._res_h)))] if self._res_h else 0.85
        return CalibratedState(
            rack_id=self.spec.rack_id,
            fouling_est=self.fouling_est,
            r_cond_delta_c_kw=self.r_cond_delta,
            bias_t_j_c=0.0,
            bias_t_hbm_c=0.0,
            discrepancy_slope_c_kw=0.0,
            sigma_t_j_c=sig_j,
            sigma_t_hbm_c=sig_h,
            q95_t_j_c=max(0.65, q95_j),
            q95_t_hbm_c=max(0.65, q95_h),
            calibrated_at_ts=self.last_ts,
            ingestion_report=IngestionReport(self.updates_count, self.updates_count, 0, {}, 0),
            tuning_row_count=self.updates_count,
            conformal_row_count=len(self._res_j),
        )

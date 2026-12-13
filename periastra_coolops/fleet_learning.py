"""Pillar E: Opt-in privacy-preserving federated fleet learning & 14-day site adaptation.

Shares ONLY anonymized physical parameter summaries (`r_cond_delta_c_kw`, `fouling_est`,
`bias_t_j_c`, `bias_t_hbm_c`, `discrepancy_slope_c_kw`, `n_samples`) across participating
sites — zero raw telemetry, hostnames, IP addresses, or timestamps ever leave a facility.

Computes an empirical-Bayes hierarchical prior over fleet thermal-resistance offsets and
shrinks small-sample new-site calibrations toward the fleet prior, accelerating cold-start
accuracy within <= 14 days of site data while remaining strictly split-conformal calibrated.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any, Mapping, Sequence

from .calibration import CalibratedState, calibrate_rack_from_telemetry, predict_calibrated
from .physics import RackModelSpec


@dataclass(frozen=True)
class SitePriorSummary:
    """Anonymized parameter summary safe for opt-in federated aggregation (zero PII / raw data)."""

    site_hash: str
    rack_class: str
    n_samples: int
    r_cond_delta_c_kw: float
    fouling_est: float
    bias_t_j_c: float
    bias_t_hbm_c: float
    discrepancy_slope_c_kw: float


@dataclass(frozen=True)
class FederatedFleetPrior:
    """Empirical-Bayes fleet prior aggregated across >= 3 participating sites."""

    rack_class: str
    n_sites: int
    total_samples: int
    mean_r_cond_delta_c_kw: float
    std_r_cond_delta_c_kw: float
    mean_fouling: float
    std_fouling: float
    mean_bias_t_j_c: float
    mean_bias_t_hbm_c: float
    mean_discrepancy_slope_c_kw: float


def extract_site_summary(site_hash: str, rack_class: str, cal: CalibratedState) -> SitePriorSummary:
    """Export only anonymized scalar calibration summaries (zero raw rows)."""
    return SitePriorSummary(
        site_hash=site_hash,
        rack_class=rack_class,
        n_samples=cal.ingestion_report.valid_rows,
        r_cond_delta_c_kw=round(cal.r_cond_delta_c_kw, 6),
        fouling_est=round(cal.fouling_est, 5),
        bias_t_j_c=round(cal.bias_t_j_c, 4),
        bias_t_hbm_c=round(cal.bias_t_hbm_c, 4),
        discrepancy_slope_c_kw=round(cal.discrepancy_slope_c_kw, 5),
    )


def aggregate_federated_fleet_prior(summaries: Sequence[SitePriorSummary]) -> FederatedFleetPrior:
    """Aggregate opt-in anonymized site summaries into a hierarchical empirical-Bayes prior."""
    if len(summaries) < 3:
        raise ValueError("Federated fleet prior requires at least 3 opt-in sites for privacy & variance stability")
    rack_classes = {s.rack_class for s in summaries}
    if len(rack_classes) != 1:
        raise ValueError(f"Cannot mix distinct rack classes in one fleet prior: {sorted(rack_classes)}")

    w_tot = sum(max(1, s.n_samples) for s in summaries)

    def _wmean(vals: Sequence[float], weights: Sequence[int]) -> float:
        return sum(v * w for v, w in zip(vals, weights)) / max(1, sum(weights))

    def _wstd(vals: Sequence[float], weights: Sequence[int], mu: float) -> float:
        var = sum(w * (v - mu) ** 2 for v, w in zip(vals, weights)) / max(1, sum(weights))
        return max(1e-4, math.sqrt(var))

    ws = [max(1, s.n_samples) for s in summaries]
    mu_r = _wmean([s.r_cond_delta_c_kw for s in summaries], ws)
    sd_r = _wstd([s.r_cond_delta_c_kw for s in summaries], ws, mu_r)
    mu_f = _wmean([s.fouling_est for s in summaries], ws)
    sd_f = _wstd([s.fouling_est for s in summaries], ws, mu_f)
    mu_bj = _wmean([s.bias_t_j_c for s in summaries], ws)
    mu_bh = _wmean([s.bias_t_hbm_c for s in summaries], ws)
    mu_sl = _wmean([s.discrepancy_slope_c_kw for s in summaries], ws)

    return FederatedFleetPrior(
        rack_class=summaries[0].rack_class,
        n_sites=len(summaries),
        total_samples=w_tot,
        mean_r_cond_delta_c_kw=mu_r,
        std_r_cond_delta_c_kw=sd_r,
        mean_fouling=mu_f,
        std_fouling=sd_f,
        mean_bias_t_j_c=mu_bj,
        mean_bias_t_hbm_c=mu_bh,
        mean_discrepancy_slope_c_kw=mu_sl,
    )


def adapt_new_site_with_fleet_prior(
    spec: RackModelSpec,
    early_rows: Sequence[Mapping[str, Any]],
    fleet_prior: FederatedFleetPrior,
    prior_pseudo_samples: float = 24.0,
) -> CalibratedState:
    """Empirical-Bayes MAP adaptation of a new site using federated prior + early telemetry.

    Shrinks noisy early-site estimates toward the fleet prior with weight
    `lambda = prior_pseudo_samples / (prior_pseudo_samples + n_local)` and recomputes
    exact split-conformal residuals on the untouched local conformal holdout split.
    """
    local_cal = calibrate_rack_from_telemetry(spec, early_rows, alpha=0.05)
    n_local = max(1, local_cal.tuning_row_count)
    lam = prior_pseudo_samples / (prior_pseudo_samples + n_local)

    r_post = (1.0 - lam) * local_cal.r_cond_delta_c_kw + lam * fleet_prior.mean_r_cond_delta_c_kw
    f_post = max(0.0, min(0.50, (1.0 - lam) * local_cal.fouling_est + lam * fleet_prior.mean_fouling))
    bj_post = (1.0 - lam) * local_cal.bias_t_j_c + lam * fleet_prior.mean_bias_t_j_c
    bh_post = (1.0 - lam) * local_cal.bias_t_hbm_c + lam * fleet_prior.mean_bias_t_hbm_c
    sl_post = (1.0 - lam) * local_cal.discrepancy_slope_c_kw + lam * fleet_prior.mean_discrepancy_slope_c_kw

    adapted = replace(
        local_cal,
        r_cond_delta_c_kw=r_post,
        fouling_est=f_post,
        bias_t_j_c=bj_post,
        bias_t_hbm_c=bh_post,
        discrepancy_slope_c_kw=sl_post,
    )

    # Recompute exact conformal quantile on the second half of early_rows so UCB95 stays valid
    n_tot = len(early_rows)
    holdout = early_rows[max(1, n_tot // 2):]
    ej = sorted(
        abs(
            float(r["t_j_c"])
            - predict_calibrated(spec, adapted, float(r["t_sup_c"]), float(r["flow_lpm"]), float(r["t_amb_c"]), float(r["p_it_kw"])).t_j_mean_c
        )
        for r in holdout
        if r.get("t_j_c") is not None and r.get("t_sup_c") is not None and r.get("flow_lpm") is not None
    )
    eh = sorted(
        abs(
            float(r["t_hbm_c"])
            - predict_calibrated(spec, adapted, float(r["t_sup_c"]), float(r["flow_lpm"]), float(r["t_amb_c"]), float(r["p_it_kw"])).t_hbm_mean_c
        )
        for r in holdout
        if r.get("t_hbm_c") is not None and r.get("t_sup_c") is not None and r.get("flow_lpm") is not None
    )
    if ej and eh:
        k_j = min(len(ej) - 1, max(0, int(math.ceil((len(ej) + 1) * 0.95)) - 1))
        k_h = min(len(eh) - 1, max(0, int(math.ceil((len(eh) + 1) * 0.95)) - 1))
        sig_j = max(0.35, math.sqrt(sum(e * e for e in ej) / len(ej)))
        sig_h = max(0.35, math.sqrt(sum(e * e for e in eh) / len(eh)))
        adapted = replace(
            adapted,
            q95_t_j_c=max(0.45, ej[k_j]),
            q95_t_hbm_c=max(0.45, eh[k_h]),
            sigma_t_j_c=sig_j,
            sigma_t_hbm_c=sig_h,
        )
    return adapted

"""Boardroom CFO & VP-Infrastructure Executive HTML Audit Report Generator.

Produces a self-contained, zero-dependency, print-ready HTML investment & engineering audit memo
from any `run_campus_audit(...)` + optional `run_full_validation_suite()` output.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict, Optional


def _e(x: Any) -> str:
    return html.escape(str(x), quote=True)


def render_executive_html_report(
    audit_report: Dict[str, Any],
    *,
    validation_report: Optional[Dict[str, Any]] = None,
    fleet_report: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a standalone, print-ready boardroom HTML audit memo with SHA-256 receipt."""
    cfg = audit_report["config"]
    roi = audit_report["executive_roi"]
    strats = audit_report["strategies"]
    cert = audit_report["audit_certificate"]
    rack = cfg["rack"]
    hub = cfg["hub"]

    strat_rows = []
    for key, label in (
        ("legacy_chilled", "Legacy Chilled Water (22 C)"),
        ("ashrae_warm_rule", "Static ASHRAE Warm Rule (33 C)"),
        ("greedy_pue_ml", "Greedy PUE-Only ML"),
        ("periastra_coolops_mpc", "Periastra CoolOps MPC (Certified)"),
    ):
        c = strats[key]["campus_annual"]
        hi = ' class="hi"' if key == "periastra_coolops_mpc" else ""
        strat_rows.append(
            f"<tr{hi}><td><strong>{_e(label)}</strong></td>"
            f"<td class='num'>{c['mean_pue']:.3f}</td>"
            f"<td class='num'>{c['mean_wue_l_kwh']:.3f}</td>"
            f"<td class='num'>{c['mean_mfu_pct']:.1f}%</td>"
            f"<td class='num'>{int(c['n1_fail_hours_yr']):,}</td>"
            f"<td class='num'>${c['total_power_bill_usd_yr']:,.0f}</td>"
            f"<td class='num'>${c['throttled_gpu_capex_loss_usd_yr']:,.0f}</td>"
            f"<td class='num'>${c['total_economic_cost_usd_yr']:,.0f}</td></tr>"
        )

    val_section = ""
    if validation_report:
        vrows = "".join(
            f"<tr><td><code>{_e(p['pillar'])}</code></td>"
            f"<td><span class='pill {'ok' if p['passed'] else 'bad'}'>{'PASS' if p['passed'] else 'FAIL'}</span></td>"
            f"<td><code>{_e(p['metrics'])}</code></td></tr>"
            for p in validation_report["pillars"]
        )
        vs = validation_report["summary"]
        val_section = f"""
        <section>
          <h2>Published-Standard Validation Audit ({vs['pillars_passed']}/{vs['pillars_total']} Pillars Passed)</h2>
          <table>
            <thead><tr><th>Validation Pillar</th><th>Status</th><th>Measured Telemetry</th></tr></thead>
            <tbody>{vrows}</tbody>
          </table>
        </section>"""

    fleet_section = ""
    if fleet_report:
        fs = fleet_report["summary"]
        fleet_section = f"""
        <section>
          <h2>Heterogeneous Multi-CDU Cluster Straggler Audit ({fs['total_racks']} Racks · {fs['n_cdus']} CDUs)</h2>
          <div class="kpi-grid">
            <div class="kpi"><dt>Uniform Warm Cluster MFU</dt><dd class="warn">{fs['uniform_cluster_mfu_pct']:.1f}%</dd></div>
            <div class="kpi"><dt>Periastra Per-CDU Cluster MFU</dt><dd class="ok">{fs['coolops_cluster_mfu_pct']:.1f}%</dd></div>
            <div class="kpi"><dt>Uniform Straggler CapEx Burn</dt><dd class="warn">${fs['uniform_straggler_capex_loss_usd_hr']:,.0f}/hr</dd></div>
            <div class="kpi"><dt>CoolOps Straggler CapEx Burn</dt><dd class="ok">${fs['coolops_straggler_capex_loss_usd_hr']:,.0f}/hr</dd></div>
          </div>
        </section>"""

    pb = f"{roi['simple_payback_months']:.1f} months" if roi.get("simple_payback_months") else "N/A"
    irr = f"{roi['five_year_irr_pct']:.1f}%" if roi.get("five_year_irr_pct") is not None else "N/A"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Periastra CoolOps — Campus Physics &amp; ROI Audit ({_e(rack['name'])})</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:#0b0908; color:#f2ece2; margin:0; padding:32px; line-height:1.5; }}
    .wrap {{ max-width:1080px; margin:0 auto; }}
    header {{ border-bottom:2px solid #d49b54; padding-bottom:18px; margin-bottom:24px; }}
    h1 {{ margin:0 0 6px; font-size:28px; color:#f8cf74; }}
    h2 {{ font-size:18px; color:#f4be57; margin:28px 0 12px; border-bottom:1px solid rgba(212,155,84,.25); padding-bottom:6px; }}
    .meta {{ font-family:ui-monospace, monospace; font-size:12px; color:#b8aa99; }}
    .kpi-grid {{ display:grid; grid-template-columns:repeat(4, 1fr); gap:12px; margin:16px 0; }}
    .kpi {{ background:#15120e; border:1px solid rgba(212,155,84,.28); border-radius:6px; padding:12px 14px; }}
    .kpi dt {{ font-family:ui-monospace, monospace; font-size:11px; color:#9c8f7f; text-transform:uppercase; }}
    .kpi dd {{ margin:4px 0 0; font-size:20px; font-weight:700; color:#fff5dc; }}
    .kpi dd.ok {{ color:#6ee7b7; }}
    .kpi dd.warn {{ color:#f87171; }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; margin-top:8px; }}
    th, td {{ padding:9px 10px; border-bottom:1px solid rgba(212,155,84,.18); text-align:left; }}
    th {{ font-family:ui-monospace, monospace; font-size:11px; text-transform:uppercase; color:#d49b54; }}
    td.num, th.num {{ text-align:right; font-family:ui-monospace, monospace; }}
    tr.hi {{ background:rgba(244,190,87,.10); }}
    .pill {{ display:inline-block; padding:2px 8px; border-radius:4px; font-family:ui-monospace, monospace; font-size:11px; font-weight:700; }}
    .pill.ok {{ background:rgba(87,191,161,.18); color:#6ee7b7; }}
    .pill.bad {{ background:rgba(248,113,113,.2); color:#f87171; }}
    pre {{ background:#070605; border:1px solid rgba(212,155,84,.25); border-radius:6px; padding:12px; font-size:11.5px; overflow-x:auto; color:#6ee7b7; }}
    @media print {{ body {{ background:#fff; color:#111; }} .kpi {{ background:#f8f6f2; border-color:#bbb; }} .kpi dd {{ color:#111; }} }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="meta">PERIASTRA COOLOPS v0.2.0 · CERTIFIED AI CAMPUS PHYSICS &amp; FINANCIAL AUDIT</div>
      <h1>{_e(rack['name'])} — {_e(hub['name'])}</h1>
      <div class="meta">{cfg['n_racks']} Racks ({strats['periastra_coolops_mpc']['campus_annual']['campus_it_mw']} MW IT) · Coolant: {_e(roi.get('coolant', 'pg25')).upper()} · Fouling: {int(cfg['fouling']*100)}% · Horizon: {cfg['n_hours']:,} Hours</div>
    </header>

    <section>
      <h2>Executive Financial &amp; Reliability Summary</h2>
      <div class="kpi-grid">
        <div class="kpi"><dt>Annual Power Bill Savings</dt><dd class="ok">${roi['power_bill_savings_vs_legacy_usd_yr']:,.0f}/yr</dd></div>
        <div class="kpi"><dt>5-Year NPV (8% WACC)</dt><dd class="ok">${roi['five_year_npv_usd']/1e6:.2f}M</dd></div>
        <div class="kpi"><dt>Simple Payback / IRR</dt><dd>{pb} · {irr}</dd></div>
        <div class="kpi"><dt>N+1 Pump-Trip Fails</dt><dd class="ok">{int(roi['periastra_n1_fail_hours_yr'])} hrs (vs {int(roi['ashrae_warm_n1_fail_hours_yr']):,})</dd></div>
        <div class="kpi"><dt>Water Saved (Tower WUE)</dt><dd>{roi.get('water_saved_vs_legacy_m3_yr', 0):,.0f} m&sup3;/yr</dd></div>
        <div class="kpi"><dt>Scope-2 CO2 Avoided</dt><dd>{roi['co2_avoided_vs_legacy_tons_yr']:,.0f} t/yr</dd></div>
        <div class="kpi"><dt>Savings vs Warm Rule</dt><dd class="ok">${roi['total_economic_savings_vs_ashrae_warm_usd_yr']:,.0f}/yr</dd></div>
        <div class="kpi"><dt>Max 1st-Law Closure Err</dt><dd>{strats['periastra_coolops_mpc']['campus_annual']['max_first_law_error']:.2e}</dd></div>
      </div>
    </section>

    <section>
      <h2>Four-Strategy Full-Year Campus Comparison</h2>
      <table>
        <thead>
          <tr>
            <th>Control Strategy</th><th class="num">Mean PUE</th><th class="num">WUE (L/kWh)</th>
            <th class="num">Mean MFU</th><th class="num">N+1 Fails</th>
            <th class="num">Power Bill/yr</th><th class="num">Throttle Loss/yr</th><th class="num">Total Cost/yr</th>
          </tr>
        </thead>
        <tbody>{"".join(strat_rows)}</tbody>
      </table>
    </section>

    {fleet_section}
    {val_section}

    <section>
      <h2>Cryptographic SHA-256 Audit Certificate</h2>
      <pre>{_e(cert)}</pre>
    </section>
  </div>
</body>
</html>"""


def write_executive_html_report(
    path: str | Path,
    audit_report: Dict[str, Any],
    *,
    validation_report: Optional[Dict[str, Any]] = None,
    fleet_report: Optional[Dict[str, Any]] = None,
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        render_executive_html_report(audit_report, validation_report=validation_report, fleet_report=fleet_report),
        encoding="utf-8",
    )
    return out

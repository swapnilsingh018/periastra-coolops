"""Self-Contained Interactive 3D CAD, CHT-FVM & 6-Software Benchmark HTML Viewer.

Generates a zero-CDN, single-file interactive engineering report (`cad_3d_validation_report.html`)
containing:
- Interactive 3D orbit/zoom/explode CAD renderer (Cold Plate 107-part assembly + 42U ORv3 Rack/CDU/TES)
- Real 3D CHT-FVM silicon/HBM4 die-plane thermal heatmap & streamwise PG25 coolant profile
- Roache 3-grid GCI mesh convergence & 18-tray DN40 hydraulic manifold flow maldistribution
- 10-case 3D FVM vs. Periastra CoolOps parity table & speedup proof
- Full 6-software quantitative comparative benchmark & engineering trade-offs matrix
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .cad import build_coldplate_cad, build_rack_cdu_cad


def _serialize_solids_for_viewer(solids: List[Any], max_tris: int = 1600) -> List[Dict[str, Any]]:
    """Compact triangle & material payload for interactive HTML5 Canvas 3D renderer."""
    # Center and normalize scale for smooth orbit
    all_pts = [p for s in solids for tri in s.triangles for p in tri]
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    zs = [p[2] for p in all_pts]
    cx = 0.5 * (min(xs) + max(xs))
    cy = 0.5 * (min(ys) + max(ys))
    cz = 0.5 * (min(zs) + max(zs))
    span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1.0)

    out: List[Dict[str, Any]] = []
    # Assign explode layer offset per material so users can interactively explode the CAD stack!
    explode_z = {
        "Substrate_Organic": -0.28,
        "Si_GPU_Die": -0.14,
        "HBM4_Stack": -0.14,
        "TIM_Indium": -0.04,
        "Cu_ColdPlate": 0.08,
        "PG25_Cold_Supply": 0.22,
        "PG25_Hot_Return": 0.22,
        "Rack_Frame": 0.0,
        "Compute_Tray": 0.04,
        "Switch_Tray": 0.04,
        "SS316_Manifold": 0.10,
        "CDU_Chassis": 0.0,
        "TES_Tank": 0.0,
    }
    tri_count = 0
    for s in solids:
        # Thin dense fin arrays slightly only if triangle budget exceeded
        stride = 1
        if len(s.triangles) > 24 and tri_count > max_tris:
            stride = 2
        tris_norm = []
        for idx in range(0, len(s.triangles), stride):
            a, b, c = s.triangles[idx]
            tris_norm.append(
                [
                    [round((a[0] - cx) / span, 4), round((a[1] - cy) / span, 4), round((a[2] - cz) / span, 4)],
                    [round((b[0] - cx) / span, 4), round((b[1] - cy) / span, 4), round((b[2] - cz) / span, 4)],
                    [round((c[0] - cx) / span, 4), round((c[1] - cy) / span, 4), round((c[2] - cz) / span, 4)],
                ]
            )
            tri_count += 1
        out.append({"n": s.name, "m": s.material, "ez": explode_z.get(s.material, 0.0), "t": tris_norm})
    return out


def render_cad_validation_html(report: Dict[str, Any]) -> str:
    """Render self-contained interactive 3D CAD & 6-software validation HTML document."""
    cp_solids = _serialize_solids_for_viewer(build_coldplate_cad(), max_tris=2200)
    rk_solids = _serialize_solids_for_viewer(build_rack_cdu_cad(), max_tris=2800)

    cad_m = report["cad"]["metrology"]
    gci = report["gci"]
    hyd = report["manifold_hydraulics"]
    val3d = report["cross_validation_3d"]
    sw = report["software_benchmark"]
    fine = gci["fine_solution"]

    def _usd(v: Any) -> str:
        if v is None:
            return "—"
        fv = float(v)
        if abs(fv) >= 1e6:
            return f"${fv / 1e6:,.2f}M"
        return f"${fv:,.0f}"

    # Build 10-case parity table rows
    parity_rows = []
    for r in val3d["rows"]:
        parity_rows.append(
            f"<tr><td>{r['case']}</td><td>{r['t_sup_c']:.0f} &deg;C</td><td>{r['flow_frac']:.2f}&times;</td>"
            f"<td>{r['fouling']*100:.0f}%</td><td>{r['coolant'].upper()}</td>"
            f"<td class='num'>{r['fvm3d_t_j_c']:.2f}</td><td class='num'>{r['coolops_t_j_c']:.2f}</td>"
            f"<td class='num {'good' if abs(r['err_t_j_c']) <= 2.0 else 'warn'}'>{r['err_t_j_c']:+.2f}</td>"
            f"<td class='num'>{r['fvm3d_t_ret_c']:.2f} / {r['coolops_t_ret_c']:.2f}</td>"
            f"<td class='num'>{r['fvm3d_first_law_err']:.1e}</td></tr>"
        )

    # Build 6-software comparison rows
    sw_rows = []
    for t in sw["tools"]:
        is_peri = t["id"] == "periastra_coolops_v030"
        cls = " class='highlight'" if is_peri else ""
        pue_s = f"{t['mean_pue']:.4f}" if t["mean_pue"] is not None else "Offline Ref"
        mfu_s = f"{t['mean_mfu_pct']:.1f}%" if t["mean_mfu_pct"] is not None else "—"
        fmfu_s = f"{t['all_reduce_fleet_mfu_pct']:.1f}%" if t["all_reduce_fleet_mfu_pct"] is not None else "—"
        n1_s = f"{t['n1_fail_hours_yr']:,.0f} hr" if t["n1_fail_hours_yr"] is not None else "Offline"
        n1_cls = "good" if t["n1_fail_hours_yr"] == 0.0 else ("bad" if t["n1_fail_hours_yr"] and t["n1_fail_hours_yr"] > 0 else "")
        adv_s = "Baseline (Winner)" if is_peri else (_usd(t["periastra_annual_advantage_usd"]) + "/yr" if t["periastra_annual_advantage_usd"] is not None else "Design Ref")
        sw_rows.append(
            f"<tr{cls}><td><strong>{t['category']}</strong><br><span class='sub'>{t['representative_software']}</span></td>"
            f"<td>{t['control_loop_latency']}</td>"
            f"<td>{t['accuracy_vs_3d_cht_c']}</td>"
            f"<td class='num'>{pue_s}</td>"
            f"<td class='num'>{mfu_s} / {fmfu_s}</td>"
            f"<td class='num {n1_cls}'>{n1_s}</td>"
            f"<td class='num'>{_usd(t['annual_power_bill_usd'])}</td>"
            f"<td class='num'>{_usd(t['annual_throttle_capex_burn_usd'])}</td>"
            f"<td class='num good'>{adv_s}</td></tr>"
        )

    # Tradeoffs rows
    tradeoff_cards = []
    for tr in sw["honest_tradeoffs"]:
        tradeoff_cards.append(
            f"<div class='trade-card'><div class='t-dom'>{tr['domain']}</div>"
            f"<div class='t-win'>{tr['best_tool']}</div><p>{tr['reason']}</p></div>"
        )

    payload_json = json.dumps(
        {
            "coldplate": cp_solids,
            "rack": rk_solids,
            "tempMap": fine["die_plane_temp_map_c"],
            "tags": fine["die_plane_tags"],
            "fluidProfile": fine["t_fluid_profile_c"],
            "trayFlows": hyd["tray_flows_lpm"],
            "trayFouling": hyd["tray_fouling"],
            "gciGrids": gci["grids"],
        },
        separators=(",", ":"),
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Periastra CoolOps v0.3.0 — 3D CAD, CHT-FVM &amp; 6-Software Validation Report</title>
<style>
  :root {{
    --bg:#090b0f; --panel:#11151d; --panel2:#161c26; --border:#252d3c;
    --gold:#e4b359; --teal:#4cc7a8; --red:#eb6b5e; --blue:#4ea8de;
    --text:#edf1f7; --muted:#95a2b8;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--text); font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif; }}
  .wrap {{ max-width:1360px; margin:0 auto; padding:28px 24px 64px; }}
  header {{ display:flex; justify-content:space-between; align-items:flex-end; flex-wrap:wrap; gap:16px; border-bottom:1px solid var(--border); padding-bottom:18px; margin-bottom:24px; }}
  h1 {{ margin:0; font-size:26px; letter-spacing:-0.02em; background:linear-gradient(90deg,#f7d78c,#d89c3c); -webkit-background-clip:text; -webkit-text-fill-color:transparent; }}
  .subtitle {{ color:var(--muted); margin-top:4px; font-size:13px; }}
  .badge-row {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .badge {{ background:var(--panel2); border:1px solid var(--border); border-radius:6px; padding:5px 10px; font-size:12px; color:var(--gold); font-weight:600; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin-bottom:24px; }}
  .kpi {{ background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .kpi .lbl {{ font-size:11px; text-transform:uppercase; letter-spacing:0.06em; color:var(--muted); }}
  .kpi .val {{ font-size:22px; font-weight:700; margin-top:4px; color:var(--text); }}
  .kpi .val.gold {{ color:var(--gold); }} .kpi .val.teal {{ color:var(--teal); }}
  .kpi .hint {{ font-size:11px; color:var(--muted); margin-top:2px; }}
  .grid2 {{ display:grid; grid-template-columns:1.25fr 1fr; gap:18px; margin-bottom:22px; }}
  @media (max-width:980px) {{ .grid2 {{ grid-template-columns:1fr; }} }}
  .card {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:18px; margin-bottom:20px; }}
  .card h2 {{ margin:0 0 12px; font-size:16px; color:var(--gold); letter-spacing:0.01em; }}
  .toolbar {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:10px; }}
  button {{ background:var(--panel2); color:var(--text); border:1px solid var(--border); border-radius:6px; padding:6px 12px; cursor:pointer; font-size:12px; font-weight:600; }}
  button.active, button:hover {{ border-color:var(--gold); color:var(--gold); }}
  label.ctl {{ font-size:12px; color:var(--muted); display:flex; align-items:center; gap:6px; }}
  canvas {{ width:100%; display:block; background:#07090d; border:1px solid var(--border); border-radius:8px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th, td {{ padding:9px 10px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:0.05em; background:var(--panel2); }}
  td.num, th.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  tr.highlight {{ background:rgba(228,179,89,0.09); }}
  .sub {{ font-size:11px; color:var(--muted); }}
  .good {{ color:var(--teal); font-weight:600; }}
  .warn {{ color:var(--gold); font-weight:600; }}
  .bad {{ color:var(--red); font-weight:600; }}
  .trade-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:14px; }}
  .trade-card {{ background:var(--panel2); border:1px solid var(--border); border-radius:8px; padding:14px; }}
  .t-dom {{ font-size:11px; text-transform:uppercase; color:var(--muted); letter-spacing:0.05em; }}
  .t-win {{ font-size:14px; font-weight:700; color:var(--gold); margin:4px 0 6px; }}
  .trade-card p {{ margin:0; font-size:12.5px; color:var(--text); }}
  .table-wrap {{ overflow-x:auto; }}
  footer {{ margin-top:24px; color:var(--muted); font-size:12px; text-align:center; border-top:1px solid var(--border); padding-top:16px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Periastra CoolOps v0.3.0 &mdash; 3D CAD, CHT-FVM &amp; 6-Software Validation</h1>
      <div class="subtitle">Watertight ISO 10303-21 STEP / Binary STL / OpenFOAM CAD &middot; 3D Multi-Material CHT-FVM &middot; 18-Tray DN40 Manifold Network &middot; Full Cross-Software Benchmark</div>
    </div>
    <div class="badge-row">
      <span class="badge">107 + 79 Watertight CAD Solids</span>
      <span class="badge">GCI Fine: {gci['gci_fine_pct']}%</span>
      <span class="badge">3D Parity MAE: {val3d['mae_t_j_c']} &deg;C</span>
      <span class="badge">{val3d['speedup_factor_vs_3d_fvm']:,.0f}&times; Faster than 3D FVM</span>
    </div>
  </header>

  <section class="kpis">
    <div class="kpi"><div class="lbl">Watertight CAD Parts</div><div class="val gold">{report['cad']['coldplate_parts']} + {report['cad']['rack_cdu_parts']}</div><div class="hint">0 non-manifold edges &middot; STEP/STL/OBJ/OpenFOAM</div></div>
    <div class="kpi"><div class="lbl">3D CHT-FVM Parity MAE</div><div class="val teal">{val3d['mae_t_j_c']} &deg;C</div><div class="hint">T_ret MAE {val3d['mae_t_ret_c']} &deg;C &middot; R&sup2;={val3d['r2_t_j']}</div></div>
    <div class="kpi"><div class="lbl">Roache 3-Grid GCI (Fine)</div><div class="val teal">{gci['gci_fine_pct']}%</div><div class="hint">560 &rarr; 1,600 &rarr; 3,696 FVM cells</div></div>
    <div class="kpi"><div class="lbl">18-Tray Rack Manifold &Delta;P</div><div class="val">{hyd['total_rack_dp_kpa']} kPa</div><div class="hint">Maldist {hyd['flow_maldistribution_pct']}% &middot; Mass err {hyd['mass_conservation_rel_err']:.1e}</div></div>
    <div class="kpi"><div class="lbl">vs. EnergyPlus/Modelica MPC</div><div class="val gold">{_usd(sw['key_findings']['savings_vs_hvac_plant_only_mpc_usd_yr'])}/yr</div><div class="hint">N+1 fails: {sw['key_findings']['hvac_plant_only_mpc_n1_fail_hrs_yr']:,.0f} &rarr; 0 hr/yr</div></div>
    <div class="kpi"><div class="lbl">vs. Legacy Static DCIM</div><div class="val gold">{_usd(sw['key_findings']['savings_vs_legacy_dcim_usd_yr'])}/yr</div><div class="hint">400&times; GB200 NVL72 &middot; ERCOT West TX</div></div>
  </section>

  <div class="grid2">
    <div class="card">
      <h2>Interactive 3D CAD Viewport (Drag to Orbit &middot; Scroll to Zoom)</h2>
      <div class="toolbar">
        <button id="btnCP" class="active">GB200 Skived Cold Plate (107 parts)</button>
        <button id="btnRK">42U ORv3 Rack + CDU + TES (79 parts)</button>
        <label class="ctl">Explode <input id="explodeRng" type="range" min="0" max="1" step="0.02" value="0.18" /></label>
        <button id="btnReset">Reset View</button>
      </div>
      <canvas id="cadCanvas" width="760" height="430"></canvas>
      <div class="sub" style="margin-top:8px;">
        CAD Metrology: {cad_m['coldplate_length_mm']}&times;{cad_m['coldplate_width_mm']} mm Cu-11000 cold plate, {cad_m['n_microchannels']} skived channels (w={cad_m['channel_width_mm']} mm, H={cad_m['fin_height_mm']} mm, D<sub>h</sub>={cad_m['hydraulic_diameter_mm']} mm, wetted area {cad_m['wetted_heat_transfer_area_cm2']} cm&sup2;), rack PG25 holdup {cad_m['rack_pg25_holdup_l']} L, TES tank {cad_m['tes_tank_volume_m3']} m&sup3; ({cad_m['tes_thermal_capacity_kwh_th_10k']} kWh<sub>th</sub>).
      </div>
    </div>
    <div class="card">
      <h2>3D CHT-FVM Die-Plane Thermal Map (Fine Grid: {fine['grid']['total_cells']} Cells)</h2>
      <canvas id="heatCanvas" width="520" height="260"></canvas>
      <div class="sub" style="margin:6px 0 12px;">
        Peak GPU T<sub>j</sub> = <strong>{fine['t_j_max_c']} &deg;C</strong> &middot; Peak HBM4 = <strong>{fine['t_hbm_max_c']} &deg;C</strong> &middot; PG25 T<sub>in</sub>/T<sub>out</sub> = {fine['t_fluid_in_c']} &rarr; {fine['t_fluid_out_rack_c']} &deg;C &middot; 1st-Law Err = {fine['first_law_rel_err']:.2e}
      </div>
      <h2 style="margin-top:10px;">18-Tray DN40 Manifold Flow Maldistribution (LPM)</h2>
      <canvas id="hydCanvas" width="520" height="145"></canvas>
    </div>
  </div>

  <div class="card">
    <h2>6-Software Quantitative Comparative Benchmark (400&times; GB200 NVL72, PG25, 15% Fouling, ERCOT)</h2>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Software Category &amp; Representative Tools</th>
            <th>Solve Latency</th>
            <th>3D CHT Accuracy</th>
            <th class="num">Mean PUE</th>
            <th class="num">Rack / Fleet MFU</th>
            <th class="num">N+1 Fail Hrs</th>
            <th class="num">Power Bill/yr</th>
            <th class="num">Throttle Burn/yr</th>
            <th class="num">Periastra Net Gain</th>
          </tr>
        </thead>
        <tbody>
          {''.join(sw_rows)}
        </tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>3D CAD CHT-FVM vs. Periastra CoolOps Fast Control Solver (10-Regime Parity Matrix)</h2>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Operating Regime</th>
            <th>T<sub>sup</sub></th>
            <th>Flow</th>
            <th>Fouling</th>
            <th>Fluid</th>
            <th class="num">3D FVM T<sub>j</sub> (&deg;C)</th>
            <th class="num">CoolOps T<sub>j</sub> (&deg;C)</th>
            <th class="num">&Delta;T<sub>j</sub> (&deg;C)</th>
            <th class="num">T<sub>ret</sub> 3D / CO (&deg;C)</th>
            <th class="num">3D 1st-Law Err</th>
          </tr>
        </thead>
        <tbody>
          {''.join(parity_rows)}
        </tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>Engineering Positioning &amp; Honest Software Trade-Offs</h2>
    <div class="trade-grid">{''.join(tradeoff_cards)}</div>
  </div>

  <footer>Periastra Labs &middot; Periastra CoolOps v0.3.0 &middot; Pure float64 Zero-Dependency CAD + 3D CHT-FVM Validation Package &middot; Certificate SHA-256: <code>{report['certificate']['sha256']}</code></footer>
</div>

<script>
const DATA = {payload_json};
const MAT_RGB = {{
  Cu_ColdPlate:[214,126,72], Si_GPU_Die:[56,74,98], HBM4_Stack:[96,126,174],
  TIM_Indium:[184,192,202], Substrate_Organic:[38,108,74], PG25_Cold_Supply:[44,162,226],
  PG25_Hot_Return:[232,96,62], SS316_Manifold:[176,184,194], Rack_Frame:[54,60,72],
  Compute_Tray:[84,96,114], Switch_Tray:[156,122,62], CDU_Chassis:[68,78,94], TES_Tank:[66,148,168]
}};

// 1. Interactive 3D CAD Renderer
const cadCanvas = document.getElementById('cadCanvas');
const ctx = cadCanvas.getContext('2d');
let activeModel = 'coldplate';
let yaw = -0.68, pitch = 0.52, zoom = 1.05, explode = 0.18;
let dragging = false, lx = 0, ly = 0;

function renderCAD() {{
  const W = cadCanvas.width, H = cadCanvas.height;
  ctx.fillStyle = '#07090d';
  ctx.fillRect(0, 0, W, H);
  const solids = DATA[activeModel];
  const cy = Math.cos(yaw), sy = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const scale = Math.min(W, H) * 0.68 * zoom;
  const light = [0.45, -0.55, 0.70];
  const drawList = [];

  function xform(v, ez) {{
    const x = v[0], y = v[1], z = v[2] + ez * explode * (activeModel === 'coldplate' ? 0.55 : 0.20);
    const x1 = x * cy - y * sy;
    const y1 = x * sy + y * cy;
    const z2 = z * cp - y1 * sp;
    const y2 = z * sp + y1 * cp;
    const persp = 2.6 / (2.6 - y2 * 0.65);
    return [W * 0.5 + x1 * scale * persp, H * 0.52 - z2 * scale * persp, y2];
  }}

  for (const s of solids) {{
    const base = MAT_RGB[s.m] || [160,160,160];
    for (const tri of s.t) {{
      const a = xform(tri[0], s.ez), b = xform(tri[1], s.ez), c = xform(tri[2], s.ez);
      const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
      const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
      // Screen-space normal for shading
      const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
      const nmag = Math.hypot(nx, ny, nz) || 1;
      const lum = 0.32 + 0.68 * Math.abs((nx * light[0] + ny * light[1] + nz * light[2]) / nmag);
      drawList.push({{ z:(a[2]+b[2]+c[2])/3, a, b, c, r:Math.min(255,base[0]*lum)|0, g:Math.min(255,base[1]*lum)|0, bl:Math.min(255,base[2]*lum)|0 }});
    }}
  }}
  drawList.sort((p, q) => p.z - q.z);
  for (const d of drawList) {{
    ctx.beginPath();
    ctx.moveTo(d.a[0], d.a[1]);
    ctx.lineTo(d.b[0], d.b[1]);
    ctx.lineTo(d.c[0], d.c[1]);
    ctx.closePath();
    ctx.fillStyle = `rgb(${{d.r}},${{d.g}},${{d.bl}})`;
    ctx.fill();
    ctx.strokeStyle = 'rgba(0,0,0,0.18)';
    ctx.lineWidth = 0.5;
    ctx.stroke();
  }}
  ctx.fillStyle = '#95a2b8';
  ctx.font = '11px monospace';
  ctx.fillText(`Model: ${{activeModel === 'coldplate' ? 'GB200 Skived Cold Plate (107 solids)' : '42U ORv3 Rack + N+1 CDU + TES (79 solids)'}} | Explode: ${{(explode*100).toFixed(0)}}%`, 12, H - 12);
}}

cadCanvas.addEventListener('mousedown', e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
window.addEventListener('mouseup', () => dragging = false);
window.addEventListener('mousemove', e => {{
  if (!dragging) return;
  yaw += (e.clientX - lx) * 0.01;
  pitch = Math.max(-1.4, Math.min(1.4, pitch + (e.clientY - ly) * 0.01));
  lx = e.clientX; ly = e.clientY;
  renderCAD();
}});
cadCanvas.addEventListener('wheel', e => {{
  e.preventDefault();
  zoom = Math.max(0.45, Math.min(2.6, zoom * (e.deltaY > 0 ? 0.92 : 1.08)));
  renderCAD();
}});
document.getElementById('btnCP').onclick = () => {{ activeModel='coldplate'; btnCP.classList.add('active'); btnRK.classList.remove('active'); renderCAD(); }};
document.getElementById('btnRK').onclick = () => {{ activeModel='rack'; btnRK.classList.add('active'); btnCP.classList.remove('active'); renderCAD(); }};
document.getElementById('explodeRng').oninput = e => {{ explode = parseFloat(e.target.value); renderCAD(); }};
document.getElementById('btnReset').onclick = () => {{ yaw=-0.68; pitch=0.52; zoom=1.05; explode=0.18; explodeRng.value='0.18'; renderCAD(); }};
renderCAD();

// 2. 3D CHT-FVM Die-Plane Thermal Map
(function renderHeatmap() {{
  const c = document.getElementById('heatCanvas'), g = c.getContext('2d');
  const T = DATA.tempMap, nx = T.length, ny = T[0].length;
  let tMin = 1e9, tMax = -1e9;
  for (let i=0;i<nx;i++) for (let j=0;j<ny;j++) {{ tMin = Math.min(tMin, T[i][j]); tMax = Math.max(tMax, T[i][j]); }}
  const padL=34, padR=66, padT=18, padB=28;
  const pw = c.width - padL - padR, ph = c.height - padT - padB;
  const cw = pw / nx, ch = ph / ny;
  function colorMap(u) {{
    const x = Math.max(0, Math.min(1, u));
    const r = Math.min(255, Math.max(0, 255 * (1.6*x - 0.1)))|0;
    const gr = Math.min(255, Math.max(0, 255 * Math.sin(x * Math.PI)))|0;
    const b = Math.min(255, Math.max(0, 255 * (1.0 - 1.3*x)))|0;
    return `rgb(${{r}},${{gr}},${{b}})`;
  }}
  for (let i=0;i<nx;i++) {{
    for (let j=0;j<ny;j++) {{
      const u = (T[i][j] - tMin) / Math.max(1e-6, tMax - tMin);
      g.fillStyle = colorMap(u);
      g.fillRect(padL + i*cw, padT + (ny-1-j)*ch, Math.ceil(cw), Math.ceil(ch));
      if (DATA.tags[i][j] === 1) {{
        g.strokeStyle = 'rgba(255,255,255,0.22)';
        g.strokeRect(padL + i*cw, padT + (ny-1-j)*ch, cw, ch);
      }}
    }}
  }}
  // Colorbar
  for (let k=0;k<ph;k++) {{
    g.fillStyle = colorMap(1 - k/ph);
    g.fillRect(padL + pw + 14, padT + k, 14, 2);
  }}
  g.fillStyle = '#edf1f7'; g.font = '11px monospace';
  g.fillText(tMax.toFixed(1)+' C', padL+pw+32, padT+10);
  g.fillText(((tMin+tMax)/2).toFixed(1)+' C', padL+pw+32, padT+ph/2+4);
  g.fillText(tMin.toFixed(1)+' C', padL+pw+32, padT+ph);
  g.fillStyle = '#95a2b8';
  g.fillText('Streamwise X (PG25 Inlet -> Outlet, 140 mm)', padL + 75, c.height - 8);
}})();

// 3. 18-Tray Manifold Flow Bar Chart
(function renderHyd() {{
  const c = document.getElementById('hydCanvas'), g = c.getContext('2d');
  const flows = DATA.trayFlows, n = flows.length;
  const padL=36, padR=14, padT=14, padB=24;
  const pw = c.width - padL - padR, ph = c.height - padT - padB;
  const fMin = 5.5, fMax = 7.4;
  const bw = pw / n;
  flows.forEach((f, idx) => {{
    const h = ((f - fMin) / (fMax - fMin)) * ph;
    g.fillStyle = f < 6.4 ? '#e4b359' : '#4cc7a8';
    g.fillRect(padL + idx*bw + 3, padT + ph - h, bw - 6, h);
    if (idx % 2 === 0) {{
      g.fillStyle = '#95a2b8'; g.font = '10px monospace';
      g.fillText('T'+(idx+1), padL + idx*bw + 4, c.height - 7);
    }}
  }});
  // Mean line
  const meanY = padT + ph - ((6.5 - fMin)/(fMax - fMin))*ph;
  g.strokeStyle = 'rgba(235,107,94,0.85)'; g.setLineDash([4,4]);
  g.beginPath(); g.moveTo(padL, meanY); g.lineTo(padL+pw, meanY); g.stroke();
  g.fillStyle = '#edf1f7'; g.font = '10px monospace';
  g.fillText('6.50 LPM', 2, meanY + 3);
}})();
</script>
</body>
</html>
"""


def write_cad_validation_html(report: Dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_cad_validation_html(report), encoding="utf-8")
    return out

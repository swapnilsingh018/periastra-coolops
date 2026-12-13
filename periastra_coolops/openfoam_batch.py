"""Stage 2b OpenFOAM 30-Point Batch Runner & Stage 3 Zero-Write Shadow Deployment Kit.

Provides turnkey, zero-dependency generators for:
1. Stage 2b External 3D OpenFOAM Validation (`export_openfoam_stage2b_batch`):
   - Exports all 30 frozen LHS `chtMultiRegionSimpleFoam` cases + 3-grid ASME V&V 20
     Roache GCI mesh study (`coarse`, `medium`, `fine` at uniform refinement r = 2.0).
   - Injects `surfaceFieldValue` functionObjects (`heatedBaseMaxT`, `inletAvgP`,
     `outletAvgP`) into each case's `system/controlDict` for deterministic extraction.
   - Emits `run_all_openfoam.sh`, `Dockerfile.openfoam`, and `README_STAGE2B.md` so
     any Linux/WSL/Docker host with OpenFOAM v2312/v2406 can execute all 33 cases
     and produce a SHA-256 signed Stage 2b validation report in one command.
2. Stage 3 Zero-Write Shadow Deployment Kit (`export_stage3_shadow_deploy_kit`):
   - Emits `Dockerfile.shadow`, `docker-compose.shadow.yml`, hardened
     `periastra-coolops-shadow.service` (systemd), `shadow_config.json`, and
     `README_STAGE3_SHADOW.md` enforcing `READ_ONLY_ADVISORY` and zero OT writes.
"""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
import re
from typing import Any

from .openfoam_casegen import (
    HeldOutCasePoint,
    compute_roache_gci,
    evaluate_openfoam_heldout_csv,
    generate_lhs_30_manifest,
    render_openfoam_case_files,
)
from .physics import MicrochannelGeometry


_CONTROL_DICT_FUNCTIONS = """
functions
{
    heatedBaseMaxT
    {
        type            surfaceFieldValue;
        libs            ("libfieldFunctionObjects.so");
        region          copperBase;
        writeControl    writeTime;
        writeFields     false;
        regionType      patch;
        name            heatedBase;
        operation       max;
        fields          (T);
    }
    inletAvgP
    {
        type            surfaceFieldValue;
        libs            ("libfieldFunctionObjects.so");
        region          coolant;
        writeControl    writeTime;
        writeFields     false;
        regionType      patch;
        name            inlet;
        operation       areaAverage;
        fields          (p_rgh);
    }
    outletAvgP
    {
        type            surfaceFieldValue;
        libs            ("libfieldFunctionObjects.so");
        region          coolant;
        writeControl    writeTime;
        writeFields     false;
        regionType      patch;
        name            outlet;
        operation       areaAverage;
        fields          (p_rgh);
    }
}
"""


def render_openfoam_case_files_with_probes(
    point: HeldOutCasePoint,
    grid_scale: float = 1.0,
    spec: MicrochannelGeometry | None = None,
) -> dict[str, str]:
    """Render an OpenFOAM CHT case with postProcessing probes and optional grid scaling."""
    if grid_scale <= 0.0:
        raise ValueError("grid_scale must be strictly positive")
    files = render_openfoam_case_files(point, spec=spec)
    files["system/controlDict"] = files["system/controlDict"].rstrip() + "\n" + _CONTROL_DICT_FUNCTIONS.lstrip()

    if abs(grid_scale - 1.0) > 1e-9:
        bmd = files["system/blockMeshDict"]
        nx = max(8, int(round(60 * grid_scale)))
        ny = max(4, int(round(12 * grid_scale)))
        nz_s = max(4, int(round(10 * grid_scale)))
        nz_f = max(4, int(round(16 * grid_scale)))
        bmd = re.sub(
            r"copperBase \(\d+ \d+ \d+\)",
            f"copperBase ({nx} {ny} {nz_s})",
            bmd,
        )
        bmd = re.sub(
            r"coolant \(\d+ \d+ \d+\)",
            f"coolant ({nx} {ny} {nz_f})",
            bmd,
        )
        files["system/blockMeshDict"] = bmd
    return files


def _write_case_dir(case_dir: str, files: dict[str, str]) -> list[str]:
    written: list[str] = []
    for rel, content in files.items():
        full = os.path.join(case_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        written.append(full)
    return written


def _render_run_all_script() -> str:
    return """#!/usr/bin/env bash
set -euo pipefail

# Periastra CoolOps Stage 2b External 3D OpenFOAM Batch Runner
# Executes all 30 frozen LHS chtMultiRegionSimpleFoam cases + 3-grid Roache GCI study,
# extracts T_max (C) and dP (kPa), and scores against Stage 2 Criterion 1.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="${SCRIPT_DIR}/manifest_30pt_lhs.json"
OUT_CSV="${SCRIPT_DIR}/openfoam_heldout_30.csv"
GCI_JSON="${SCRIPT_DIR}/gci_3grid.json"
REPORT_JSON="${SCRIPT_DIR}/stage2b_validation_report.json"

if ! command -v chtMultiRegionSimpleFoam >/dev/null 2>&1; then
  echo "ERROR: OpenFOAM (chtMultiRegionSimpleFoam) not found in PATH." >&2
  echo "Run inside opencfd/openfoam-default Docker or source /usr/lib/openfoam/openfoam2406/etc/bashrc" >&2
  exit 2
fi

extract_last_val() {
  local dat_file="$1"
  awk '!/^#/ && NF>=2 {val=$2} END {print val}' "${dat_file}"
}

run_case() {
  local case_dir="$1"
  echo "[CoolOps Stage2b] Running ${case_dir} ..."
  (
    cd "${case_dir}"
    sh ./Allrun
  )
}

echo "point_id,q_flux_w_cm2,t_in_c,flow_lpm,fluid,t_max_of_c,dp_of_kpa" > "${OUT_CSV}"

python3 - "${MANIFEST}" <<'PYEOF' | while IFS=, read -r pid qf tin flw fld; do
import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
for p in m["points"]:
    print(f"{p['point_id']},{p['q_flux_w_cm2']},{p['t_in_c']},{p['flow_lpm']},{p['fluid']}")
PYEOF
  cdir="${SCRIPT_DIR}/cases/${pid}"
  run_case "${cdir}"
  t_file="$(find "${cdir}/postProcessing/heatedBaseMaxT" -name 'surfaceFieldValue.dat' | sort | tail -n 1)"
  pi_file="$(find "${cdir}/postProcessing/inletAvgP" -name 'surfaceFieldValue.dat' | sort | tail -n 1)"
  po_file="$(find "${cdir}/postProcessing/outletAvgP" -name 'surfaceFieldValue.dat' | sort | tail -n 1)"
  t_k="$(extract_last_val "${t_file}")"
  p_in="$(extract_last_val "${pi_file}")"
  p_out="$(extract_last_val "${po_file}")"
  t_c="$(python3 -c "print(round(${t_k} - 273.15, 4))")"
  dp_kpa="$(python3 -c "print(round(abs(${p_in} - ${p_out}) / 1000.0, 4))")"
  echo "${pid},${qf},${tin},${flw},${fld},${t_c},${dp_kpa}" >> "${OUT_CSV}"
done

if [ -d "${SCRIPT_DIR}/gci_study/coarse" ]; then
  for lvl in coarse medium fine; do
    run_case "${SCRIPT_DIR}/gci_study/${lvl}"
  done
  tc="$(extract_last_val "$(find "${SCRIPT_DIR}/gci_study/coarse/postProcessing/heatedBaseMaxT" -name 'surfaceFieldValue.dat' | sort | tail -n 1)")"
  tm="$(extract_last_val "$(find "${SCRIPT_DIR}/gci_study/medium/postProcessing/heatedBaseMaxT" -name 'surfaceFieldValue.dat' | sort | tail -n 1)")"
  tf="$(extract_last_val "$(find "${SCRIPT_DIR}/gci_study/fine/postProcessing/heatedBaseMaxT" -name 'surfaceFieldValue.dat' | sort | tail -n 1)")"
  python3 - "${GCI_JSON}" "${tc}" "${tm}" "${tf}" <<'PYEOF'
import json, sys
out = {
    "point_id": "OF_LHS_01",
    "r21": 2.0,
    "r32": 2.0,
    "phi_coarse_c": round(float(sys.argv[2]) - 273.15, 4),
    "phi_medium_c": round(float(sys.argv[3]) - 273.15, 4),
    "phi_fine_c": round(float(sys.argv[4]) - 273.15, 4),
}
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    json.dump(out, fh, indent=2)
PYEOF
fi

if python3 -c "import periastra_coolops" >/dev/null 2>&1; then
  python3 -m periastra_coolops.cli openfoam-score --csv "${OUT_CSV}" --gci-json "${GCI_JSON}" --out "${REPORT_JSON}"
  echo "[CoolOps Stage2b] Validation report written to ${REPORT_JSON}"
else
  echo "[CoolOps Stage2b] Extracted ${OUT_CSV}; run 'periastra-coolops openfoam-score --csv ${OUT_CSV} --gci-json ${GCI_JSON}' to score."
fi
"""


def _render_dockerfile_openfoam() -> str:
    return """# Periastra CoolOps Stage 2b — External 3D OpenFOAM chtMultiRegionSimpleFoam Runner
FROM opencfd/openfoam-default:2406

USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*

WORKDIR /work/stage2b
COPY . /work/stage2b/

RUN chmod +x /work/stage2b/run_all_openfoam.sh

# Source OpenFOAM environment and run all 30 frozen LHS cases + 3-grid GCI study
ENTRYPOINT ["/bin/bash", "-lc", "source /usr/lib/openfoam/openfoam2406/etc/bashrc && /work/stage2b/run_all_openfoam.sh"]
"""


def _render_stage2b_readme(manifest_sha: str) -> str:
    return f"""# Periastra CoolOps — Stage 2b External 3D OpenFOAM Validation Kit

- **Frozen 30-Point LHS Manifest SHA-256:** `{manifest_sha}`
- **Stage 2 Criterion 1 Pass Thresholds:** `n >= 30`, `MAE <= 1.0 C`, `Max Error <= 2.5 C`, `dP MAPE <= 10.0%`, `Roache GCI_fine < 1.0%`
- **Honesty Guardrail:** Passing Stage 2b validates the thermal-hydraulic surrogate against external 3D FVM CHT (`chtMultiRegionSimpleFoam`), and leaves `PHYSICAL_FACILITY_VALIDATED = False` until Stage 3 physical cold-plate & live facility telemetry gates pass.

## One-Command Execution (Docker)

```bash
docker build -f Dockerfile.openfoam -t coolops-stage2b .
docker run --rm -v "$PWD:/work/stage2b" coolops-stage2b
```

## Native Linux / WSL2 Execution

```bash
source /usr/lib/openfoam/openfoam2406/etc/bashrc
chmod +x ./run_all_openfoam.sh
./run_all_openfoam.sh
```

## Scoring Extracted Results

```bash
periastra-coolops openfoam-score \\
  --csv openfoam_heldout_30.csv \\
  --gci-json gci_3grid.json \\
  --out stage2b_validation_report.json
```
"""


def export_openfoam_stage2b_batch(
    output_dir: str,
    include_gci: bool = True,
    seed: int = 202612,
    spec: MicrochannelGeometry | None = None,
) -> dict[str, Any]:
    """Export all 30 frozen LHS OpenFOAM cases + 3-grid Roache GCI study + Docker/bash runner."""
    os.makedirs(output_dir, exist_ok=True)
    manifest = generate_lhs_30_manifest(n_points=30, seed=seed)

    manifest_path = os.path.join(output_dir, "manifest_30pt_lhs.json")
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)

    exported_cases: list[str] = []
    for pt_dict in manifest["points"]:
        pt = HeldOutCasePoint(**pt_dict)
        cdir = os.path.join(output_dir, "cases", pt.point_id)
        files = render_openfoam_case_files_with_probes(pt, grid_scale=1.0, spec=spec)
        _write_case_dir(cdir, files)
        exported_cases.append(pt.point_id)

    gci_levels: list[str] = []
    if include_gci:
        pt0 = HeldOutCasePoint(**manifest["points"][0])
        for label, scale in (("coarse", 0.5), ("medium", 1.0), ("fine", 2.0)):
            gdir = os.path.join(output_dir, "gci_study", label)
            files = render_openfoam_case_files_with_probes(pt0, grid_scale=scale, spec=spec)
            _write_case_dir(gdir, files)
            gci_levels.append(label)

    for fname, body in (
        ("run_all_openfoam.sh", _render_run_all_script()),
        ("Dockerfile.openfoam", _render_dockerfile_openfoam()),
        ("README_STAGE2B.md", _render_stage2b_readme(manifest["manifest_sha256"])),
    ):
        with open(os.path.join(output_dir, fname), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)

    return {
        "schema": "periastra.coolops.stage2b_batch_export.v1",
        "physical_facility_validated": False,
        "external_openfoam_executed": False,
        "output_dir": os.path.abspath(output_dir),
        "manifest_sha256": manifest["manifest_sha256"],
        "n_cases_exported": len(exported_cases),
        "gci_levels_exported": gci_levels,
        "files_root": ["manifest_30pt_lhs.json", "run_all_openfoam.sh", "Dockerfile.openfoam", "README_STAGE2B.md"],
    }


def score_stage2b_openfoam_results(
    csv_text: str,
    gci_payload: dict[str, Any] | None = None,
    spec: MicrochannelGeometry | None = None,
) -> dict[str, Any]:
    """Score external OpenFOAM 30-point CSV (+ optional 3-grid GCI JSON) into a SHA-256 report."""
    ev = evaluate_openfoam_heldout_csv(csv_text, spec=spec)
    gci_block: dict[str, Any] | None = None
    gci_ok = True
    if gci_payload is not None:
        res = compute_roache_gci(
            phi_coarse=float(gci_payload["phi_coarse_c"]),
            phi_medium=float(gci_payload["phi_medium_c"]),
            phi_fine=float(gci_payload["phi_fine_c"]),
            r21=float(gci_payload.get("r21", 2.0)),
            r32=float(gci_payload.get("r32", 2.0)),
        )
        gci_ok = res.gci_fine_pct < 1.0
        gci_block = {**asdict(res), "gci_fine_under_1pct": gci_ok}

    stage2b_passed = bool(ev["passed"] and gci_ok)
    report: dict[str, Any] = {
        "schema": "periastra.coolops.stage2b_validation_report.v1",
        "physical_facility_validated": False,
        "stage2b_external_cfd_passed": stage2b_passed,
        "heldout_evaluation": ev,
        "roache_gci_study": gci_block,
    }
    canon = json.dumps(report, sort_keys=True, separators=(",", ":")).encode("utf-8")
    report["report_sha256"] = hashlib.sha256(canon).hexdigest()
    return report


def export_stage3_shadow_deploy_kit(
    output_dir: str,
    site_id: str = "SITE_ALPHA_01",
    poll_interval_s: float = 5.0,
) -> dict[str, Any]:
    """Generate a hardened, zero-write Stage 3 shadow-mode deployment kit (Docker + systemd)."""
    if not site_id or not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", site_id):
        raise ValueError("site_id must be 3-64 alphanumeric/._- characters")
    if poll_interval_s < 1.0 or poll_interval_s > 300.0:
        raise ValueError("poll_interval_s must be in [1.0, 300.0]")

    os.makedirs(output_dir, exist_ok=True)

    shadow_cfg = {
        "schema": "periastra.coolops.stage3_shadow_config.v1",
        "site_id": site_id,
        "authority_mode": "READ_ONLY_ADVISORY",
        "physical_facility_validated": False,
        "ot_writes_permitted": False,
        "poll_interval_s": poll_interval_s,
        "storage": {
            "sqlite_wal_path": "/var/lib/periastra-coolops/shadow_ledger.sqlite3",
            "jsonl_audit_path": "/var/lib/periastra-coolops/shadow_ledger.jsonl",
        },
        "protocols": {
            "modbus_tcp": {
                "enabled": True,
                "allowed_function_codes": [3, 4],
                "blocked_write_function_codes": [5, 6, 15, 16],
                "host": "10.0.10.21",
                "port": 502,
            },
            "redfish": {
                "enabled": True,
                "allowed_methods": ["GET"],
                "base_url": "https://10.0.10.22/redfish/v1/ThermalEquipment/CDUs/1",
            },
        },
    }

    dockerfile_shadow = """# Periastra CoolOps Stage 3 Zero-Write Shadow Daemon (Zero External Python Deps)
FROM python:3.12-slim

RUN useradd --create-home --uid 10001 coolops && mkdir -p /var/lib/periastra-coolops && chown coolops:coolops /var/lib/periastra-coolops
WORKDIR /app
COPY periastra_coolops /app/periastra_coolops

ENV PYTHONDONTWRITEBYTECODE=1 \\
    PYTHONUNBUFFERED=1 \\
    PERI_AUTHORITY_MODE=READ_ONLY_ADVISORY \\
    PERI_PHYSICAL_FACILITY_VALIDATED=false

USER coolops
EXPOSE 8091
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python3 -c "import periastra_coolops as p; assert not p.PHYSICAL_FACILITY_VALIDATED and p.DEFAULT_AUTHORITY_MODE == 'READ_ONLY_ADVISORY'"
CMD ["python3", "-m", "periastra_coolops.cli", "stage1-gate"]
"""

    compose_yml = f"""services:
  coolops-shadow:
    build:
      context: .
      dockerfile: Dockerfile.shadow
    container_name: periastra-coolops-shadow-{site_id.lower()}
    restart: unless-stopped
    read_only: true
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    environment:
      PERI_SITE_ID: "{site_id}"
      PERI_AUTHORITY_MODE: "READ_ONLY_ADVISORY"
      PERI_PHYSICAL_FACILITY_VALIDATED: "false"
      PERI_POLL_INTERVAL_S: "{poll_interval_s}"
    ports:
      - "127.0.0.1:8091:8091"
    volumes:
      - ./shadow_config.json:/etc/periastra-coolops/shadow_config.json:ro
      - coolops_shadow_data:/var/lib/periastra-coolops:rw

volumes:
  coolops_shadow_data:
"""

    systemd_unit = f"""[Unit]
Description=Periastra CoolOps Stage 3 Zero-Write Shadow Mode Daemon ({site_id})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=coolops
Group=coolops
WorkingDirectory=/opt/periastra-coolops
Environment=PERI_SITE_ID={site_id}
Environment=PERI_AUTHORITY_MODE=READ_ONLY_ADVISORY
Environment=PERI_PHYSICAL_FACILITY_VALIDATED=false
Environment=PERI_POLL_INTERVAL_S={poll_interval_s}
ExecStart=/usr/bin/python3 -m periastra_coolops.cli serve --host 127.0.0.1 --port 8091 --token ${{COOLOPS_API_TOKEN}}
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/var/lib/periastra-coolops

[Install]
WantedBy=multi-user.target
"""

    readme_shadow = f"""# Periastra CoolOps — Stage 3 Zero-Write Shadow Deployment Kit ({site_id})

- **Authority Mode:** `READ_ONLY_ADVISORY` (hard-enforced; Modbus FC05/FC06/FC15/FC16 and Redfish PATCH/POST/PUT/DELETE are structurally rejected).
- **Hardware Status:** `PHYSICAL_FACILITY_VALIDATED = False` until 30-day continuous shadow residuals pass Stage 3 gates (`MAE <= 1.2 C`, `95% conformal coverage >= 93%`, `zero unhandled crashes`).

## Quick Preflight (Docker Compose)

```bash
docker compose -f docker-compose.shadow.yml config
docker compose -f docker-compose.shadow.yml up -d
```

## Native Linux (systemd)

```bash
sudo install -m 0644 periastra-coolops-shadow.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now periastra-coolops-shadow.service
```
"""

    files_written = {
        "shadow_config.json": json.dumps(shadow_cfg, indent=2) + "\n",
        "Dockerfile.shadow": dockerfile_shadow,
        "docker-compose.shadow.yml": compose_yml,
        "periastra-coolops-shadow.service": systemd_unit,
        "README_STAGE3_SHADOW.md": readme_shadow,
    }
    for fname, body in files_written.items():
        with open(os.path.join(output_dir, fname), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)

    canon = json.dumps(shadow_cfg, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "schema": "periastra.coolops.stage3_deploy_kit.v1",
        "site_id": site_id,
        "authority_mode": "READ_ONLY_ADVISORY",
        "physical_facility_validated": False,
        "output_dir": os.path.abspath(output_dir),
        "config_sha256": hashlib.sha256(canon).hexdigest(),
        "files": sorted(files_written.keys()),
    }

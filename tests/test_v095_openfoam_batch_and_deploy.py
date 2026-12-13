"""Unit tests for Stage 2b OpenFOAM 30-point batch runner & Stage 3 shadow deployment kit."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from periastra_coolops.cli import main as cli_main
from periastra_coolops.openfoam_batch import (
    export_openfoam_stage2b_batch,
    export_stage3_shadow_deploy_kit,
    render_openfoam_case_files_with_probes,
    score_stage2b_openfoam_results,
)
from periastra_coolops.openfoam_casegen import (
    HeldOutCasePoint,
    default_coldplate_geometry,
    generate_lhs_30_manifest,
)
from periastra_coolops.physics import microchannel_cht_solve


class TestStage2bOpenFOAMBatchAndDeployKit(unittest.TestCase):
    def test_probes_and_grid_scaling(self) -> None:
        pt = HeldOutCasePoint("OF_LHS_01", 80.0, 25.0, 1.8, "pg25", 0.05, 0.05)
        coarse = render_openfoam_case_files_with_probes(pt, grid_scale=0.5)
        fine = render_openfoam_case_files_with_probes(pt, grid_scale=2.0)
        self.assertIn("heatedBaseMaxT", coarse["system/controlDict"])
        self.assertIn("inletAvgP", coarse["system/controlDict"])
        self.assertIn("outletAvgP", coarse["system/controlDict"])
        self.assertIn("copperBase (30 6 5)", coarse["system/blockMeshDict"])
        self.assertIn("coolant (30 6 8)", coarse["system/blockMeshDict"])
        self.assertIn("copperBase (120 24 20)", fine["system/blockMeshDict"])
        self.assertIn("coolant (120 24 32)", fine["system/blockMeshDict"])
        with self.assertRaises(ValueError):
            render_openfoam_case_files_with_probes(pt, grid_scale=0.0)

    def test_export_30_point_batch_and_gci(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            summary = export_openfoam_stage2b_batch(tmp, include_gci=True)
            self.assertFalse(summary["physical_facility_validated"])
            self.assertFalse(summary["external_openfoam_executed"])
            self.assertEqual(summary["n_cases_exported"], 30)
            self.assertEqual(summary["gci_levels_exported"], ["coarse", "medium", "fine"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "manifest_30pt_lhs.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "run_all_openfoam.sh")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "Dockerfile.openfoam")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "cases", "OF_LHS_30", "Allrun")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "gci_study", "fine", "system", "blockMeshDict")))

    def test_score_stage2b_cli_pass_and_fail(self) -> None:
        manifest = generate_lhs_30_manifest()
        lines = ["point_id,q_flux_w_cm2,t_in_c,flow_lpm,fluid,t_max_of_c,dp_of_kpa"]
        bad_lines = list(lines)
        for idx, pt in enumerate(manifest["points"]):
            fl = "water" if pt["fluid"] == "water" else "pg25"
            ms = default_coldplate_geometry(fluid=fl)
            pred = microchannel_cht_solve(ms, pt["flow_lpm"] / 60000.0, pt["q_flux_w_cm2"] * 1e4 * ms.heated_area_m2, pt["t_in_c"])
            t_of = pred.t_wall_max_c + (0.25 if idx % 2 == 0 else -0.20)
            dp_of = pred.dp_kpa * 1.02
            lines.append(f"{pt['point_id']},{pt['q_flux_w_cm2']},{pt['t_in_c']},{pt['flow_lpm']},{pt['fluid']},{t_of:.4f},{dp_of:.4f}")
            bad_lines.append(f"{pt['point_id']},{pt['q_flux_w_cm2']},{pt['t_in_c']},{pt['flow_lpm']},{pt['fluid']},{t_of + 4.5:.4f},{dp_of:.4f}")

        gci_good = {"point_id": "OF_LHS_01", "r21": 2.0, "r32": 2.0, "phi_coarse_c": 68.40, "phi_medium_c": 68.10, "phi_fine_c": 68.02}
        rep_pass = score_stage2b_openfoam_results("\n".join(lines), gci_payload=gci_good)
        self.assertTrue(rep_pass["stage2b_external_cfd_passed"])
        self.assertFalse(rep_pass["physical_facility_validated"])
        self.assertEqual(len(rep_pass["report_sha256"]), 64)

        with tempfile.TemporaryDirectory() as tmp:
            p_csv = os.path.join(tmp, "pass.csv")
            f_csv = os.path.join(tmp, "fail.csv")
            g_json = os.path.join(tmp, "gci.json")
            out_json = os.path.join(tmp, "report.json")
            with open(p_csv, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            with open(f_csv, "w", encoding="utf-8") as fh:
                fh.write("\n".join(bad_lines) + "\n")
            with open(g_json, "w", encoding="utf-8") as fh:
                json.dump(gci_good, fh)

            rc_pass = cli_main(["openfoam-score", "--csv", p_csv, "--gci-json", g_json, "--out", out_json])
            self.assertEqual(rc_pass, 0)
            self.assertTrue(os.path.isfile(out_json))
            rc_fail = cli_main(["openfoam-score", "--csv", f_csv, "--gci-json", g_json])
            self.assertEqual(rc_fail, 1)

    def test_stage3_shadow_deploy_kit_zero_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc = cli_main(["shadow-deploy-kit", "--out-dir", tmp, "--site-id", "DC_US_EAST_01", "--poll-interval", "5.0"])
            self.assertEqual(rc, 0)
            cfg = json.load(open(os.path.join(tmp, "shadow_config.json"), encoding="utf-8"))
            self.assertEqual(cfg["authority_mode"], "READ_ONLY_ADVISORY")
            self.assertFalse(cfg["physical_facility_validated"])
            self.assertFalse(cfg["ot_writes_permitted"])
            self.assertEqual(cfg["protocols"]["modbus_tcp"]["allowed_function_codes"], [3, 4])
            compose = open(os.path.join(tmp, "docker-compose.shadow.yml"), encoding="utf-8").read()
            self.assertIn("read_only: true", compose)
            self.assertIn("READ_ONLY_ADVISORY", compose)
            systemd = open(os.path.join(tmp, "periastra-coolops-shadow.service"), encoding="utf-8").read()
            self.assertIn("ProtectSystem=strict", systemd)
            self.assertIn("NoNewPrivileges=true", systemd)
            with self.assertRaises(ValueError):
                export_stage3_shadow_deploy_kit(tmp, site_id="bad site!")


if __name__ == "__main__":
    unittest.main()

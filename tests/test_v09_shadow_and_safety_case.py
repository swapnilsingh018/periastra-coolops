"""Tests for CoolOps v0.9.0 ShadowModeDaemon (Stage 3 zero-write) & Stage 6 Safety Case / 10 Failover Drills."""

from __future__ import annotations

import io
import json
import os
import random
import tempfile
import unittest
from contextlib import redirect_stdout

from periastra_coolops.baselines import independent_plant_step, sample_random_facility
from periastra_coolops.calibration import calibrate_rack_from_telemetry
from periastra_coolops.cli import main as cli_main
from periastra_coolops.ot_security import PersistentAuditLedger
from periastra_coolops.physics import RackModelSpec
from periastra_coolops.protocols import encode_sample_to_registers
from periastra_coolops.safety_case import generate_safety_case_report, run_10_failover_drills
from periastra_coolops.shadow_runtime import ShadowModeDaemon


class TestV09ShadowAndSafetyCase(unittest.TestCase):
    def test_shadow_mode_daemon_zero_writes_modbus_redfish_and_wal_audit(self) -> None:
        rng = random.Random(909)
        spec = RackModelSpec()
        truth = sample_random_facility(rng)
        cal_rows = [
            independent_plant_step(spec, truth, 24.0, spec.nom_flow_lpm, 24.0, 50.0, 0.90, i * 300.0, rng)
            for i in range(28)
        ]
        cal = calibrate_rack_from_telemetry(spec, cal_rows)

        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "shadow.db")
            jsonl_path = os.path.join(td, "shadow_log.jsonl")
            ledger = PersistentAuditLedger(db_path)
            try:
                daemon = ShadowModeDaemon("site-shadow-01", spec, cal, ledger, jsonl_log_path=jsonl_path)
                self.assertEqual(daemon.authority_mode, "READ_ONLY_ADVISORY")
                self.assertEqual(daemon.writes_issued, 0)

                # 1. Process 6 clean samples via dict, Modbus registers, and Redfish JSON
                for k in range(6):
                    pt = independent_plant_step(spec, truth, 24.0, spec.nom_flow_lpm, 24.0, 50.0, 0.90, (40 + k) * 3600.0, rng)
                    if k == 2:
                        regs = encode_sample_to_registers(pt)
                        rec = daemon.process_modbus_registers(regs, timestamp=pt["timestamp"])
                    elif k == 3:
                        rf = {
                            "LiquidCooling": {
                                "SupplyTemperatureCelsius": pt["t_sup_c"],
                                "ReturnTemperatureCelsius": pt["t_out_c"],
                                "FlowRateLitersPerMinute": pt["flow_lpm"],
                                "DifferentialPressurekPa": pt["dp_kpa"],
                            },
                            "Thermal": {"MaxGpuJunctionCelsius": pt["t_j_c"], "MaxHbmCelsius": pt["t_hbm_c"]},
                            "Power": {"TotalRackPowerkW": pt["p_it_kw"]},
                            "Environment": {"AmbientTemperatureCelsius": pt["t_amb_c"], "RelativeHumidityPercent": pt["rh_pct"]},
                        }
                        rec = daemon.process_redfish_snapshot(rf, timestamp=pt["timestamp"])
                    else:
                        rec = daemon.process_sample(pt)
                    self.assertTrue(rec.valid)
                    self.assertEqual(rec.writes_issued, 0)
                    self.assertIsNotNone(rec.headroom_kw)

                # 2. Inject corrupted unit sample (°F) & malformed Modbus/Redfish -> rejected & logged, 0 writes
                bad_rec = daemon.process_sample({**cal_rows[-1], "t_sup_c": 78.0})
                self.assertFalse(bad_rec.valid)
                self.assertEqual(bad_rec.certificate_status, "FAIL_CLOSED_BMS_BASELINE")
                bad_mb = daemon.process_modbus_registers([0], timestamp=999999.0)
                self.assertFalse(bad_mb.valid)
                bad_rf = daemon.process_redfish_snapshot({"LiquidCooling": {"TemperatureUnit": "F"}}, timestamp=999999.0)
                self.assertFalse(bad_rf.valid)

                summary = daemon.status_summary()
                self.assertFalse(summary["physical_facility_validated"])
                self.assertEqual(summary["writes_issued"], 0)
                self.assertEqual(summary["samples_rejected"], 3)
                self.assertTrue(summary["audit_chain_valid"])
                self.assertIsNotNone(summary["fouling_rul"])
                self.assertTrue(os.path.exists(jsonl_path))
                with open(jsonl_path, "r", encoding="utf-8") as f:
                    self.assertEqual(len(f.readlines()), 9)
            finally:
                ledger.close()

    def test_stage6_10_failover_drills_and_safety_case_cli(self) -> None:
        drills = run_10_failover_drills()
        self.assertTrue(drills["passed"], f"Failover drills failed: {drills}")
        self.assertEqual(drills["drills_passed"], 10)
        self.assertEqual(drills["drills_total"], 10)
        self.assertLess(drills["max_rollback_ms"], 10000.0)
        self.assertTrue(drills["audit_chain_valid"])

        sc = generate_safety_case_report()
        self.assertFalse(sc["physical_facility_validated"])
        self.assertFalse(sc["unattended_write_authorized"])
        self.assertEqual(len(sc["hazard_register"]), 6)
        self.assertEqual(len(sc["sha256"]), 64)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["safety-case"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["sil_failover_drills"]["passed"])


if __name__ == "__main__":
    unittest.main()

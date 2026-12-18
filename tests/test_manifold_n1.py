import unittest

from periastra_coolops.manifold import ManifoldSpec, solve_multirack_manifold
from periastra_coolops.physics import RackModelSpec


class TestCoolOpsMultiRackManifold(unittest.TestCase):
    def test_zero_header_resistance_symmetry_and_first_law_closure(self):
        rack = RackModelSpec()
        mf = ManifoldSpec(n_racks=8, topology="z_type", header_diameter_m=2.0, header_friction_factor=0.0, header_minor_k_per_tee=0.0)
        res = solve_multirack_manifold(rack, mf, t_sup_c=28.0, total_flow_frac=1.0, t_amb_c=28.0)
        self.assertLess(res.kirchhoff_rel_err, 1e-13)
        self.assertLess(res.first_law_rel_err, 1e-13)
        self.assertAlmostEqual(res.maldistribution_ratio, 1.0, places=10)
        for qf in res.rack_flow_fracs:
            self.assertAlmostEqual(qf, 1.0, places=10)

    def test_z_type_beats_u_type_maldistribution_and_starved_rack_runs_hotter(self):
        rack = RackModelSpec()
        mf_u = ManifoldSpec(n_racks=10, topology="u_type", header_diameter_m=0.065, rack_pitch_m=0.9)
        mf_z = ManifoldSpec(n_racks=10, topology="z_type", header_diameter_m=0.065, rack_pitch_m=0.9)
        res_u = solve_multirack_manifold(rack, mf_u, t_sup_c=28.0, total_flow_frac=1.0, t_amb_c=28.0)
        res_z = solve_multirack_manifold(rack, mf_z, t_sup_c=28.0, total_flow_frac=1.0, t_amb_c=28.0)

        self.assertLess(res_u.kirchhoff_rel_err, 1e-13)
        self.assertLess(res_z.kirchhoff_rel_err, 1e-13)
        self.assertLess(res_u.first_law_rel_err, 1e-13)
        self.assertLess(res_z.first_law_rel_err, 1e-13)
        # U-type starves the distal rack (rack 9) far more than reverse-return Z-type
        self.assertGreater(res_u.maldistribution_ratio, res_z.maldistribution_ratio)
        self.assertEqual(res_u.worst_rack_index, 9)
        self.assertGreater(res_u.peak_steady_t_j_c, res_z.peak_steady_t_j_c)
        # Starved U-type rack peaks hotter during N+1 pump trip than Z-type
        self.assertGreater(res_u.worst_rack_n1_transient.peak_t_j_c, res_z.worst_rack_n1_transient.peak_t_j_c)

    def test_smaller_header_increases_maldistribution_monotonically(self):
        rack = RackModelSpec()
        r_wide = solve_multirack_manifold(rack, ManifoldSpec(n_racks=8, topology="u_type", header_diameter_m=0.10), t_sup_c=28.0)
        r_narrow = solve_multirack_manifold(rack, ManifoldSpec(n_racks=8, topology="u_type", header_diameter_m=0.055), t_sup_c=28.0)
        self.assertGreater(r_narrow.maldistribution_ratio, r_wide.maldistribution_ratio)
        self.assertLess(r_narrow.min_flow_frac, r_wide.min_flow_frac)


if __name__ == "__main__":
    unittest.main()

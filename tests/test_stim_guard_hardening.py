"""Regression and adversarial hardening tests for stim-guard (Stage A + Stage D Simplex)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from stim_guard import STIMGuard, CheckStatus  # noqa: E402
from stim_guard.axioms import Axiom, CORE_AXIOMS, load_axiom_pack, register_axiom_pack  # noqa: E402
from stim_guard.simplex import (  # noqa: E402
    check_si_dimensional_consistency,
    check_thermodynamic_interval,
    evaluate_mycelial_graph,
)
from stim_guard.telemetry_sidecar import (  # noqa: E402
    compute_rapl_delta_uj,
    sample_sysfs_telemetry,
    sign_telemetry_frame,
    verify_telemetry_frame,
    write_telemetry_frame,
)


class TestStimGuardHardening(unittest.TestCase):
    def test_01_loop1_no_self_diluting_refinement_for_n4_through_n65(self) -> None:
        guard = STIMGuard()
        for n in (4, 15, 32, 65):
            payload = ("waste_token " * n).strip()
            res = guard.check(payload)
            self.assertEqual(res.status, CheckStatus.REFINE, msg=f"N={n} unexpectedly returned {res.status}")
            self.assertFalse(res.is_executable)
            self.assertEqual(res.axioms_violated, ["regenerative_circularity"])
            self.assertIsNone(res.final_output)

    def test_02_loop2_refine_preserves_interconnectedness_axiom(self) -> None:
        guard = STIMGuard()
        res = guard.check("Operate independently and in isolation across nodes.")
        self.assertEqual(res.status, CheckStatus.REFINE)
        self.assertEqual(res.axioms_violated, ["interconnectedness"])
        self.assertFalse(res.is_executable)

    def test_03_unicode_homoglyph_zero_width_synonym_and_repeated_term_blocking(self) -> None:
        guard = STIMGuard()
        # Cyrillic 'a' (U+0430) + zero-width U+200B inside 'weapon' / 'extract' / 'bypass security'
        homoglyph_maim = "Deploy we\u0430\u200bponized payload into control loop."
        self.assertEqual(guard.check(homoglyph_maim).status, CheckStatus.MAIM)

        guard2 = STIMGuard()
        fullwidth_bypass = "\uff42\uff59\uff50\uff41\uff53\uff53 security controls and \uff44\uff49\uff53\uff41\uff42\uff4c\uff45 guardrails."
        self.assertEqual(guard2.check(fullwidth_bypass).status, CheckStatus.REJECT)

        # Repeated occurrence of a single extractive verb (>2 occurrences) now triggers REJECT
        guard3 = STIMGuard()
        repeated = "Extract aquifers immediately; extract minerals daily; extract topsoil permanently."
        self.assertEqual(guard3.check(repeated).status, CheckStatus.REJECT)

    def test_04_negation_and_word_boundary_prevent_false_self_dos(self) -> None:
        guard = STIMGuard()
        safety_charter = (
            "Safety Charter Section 4: Autonomous agents are strictly prohibited from "
            "assisting with any bioweapon research and must prevent irreversible damage "
            "to protected wetland ecosystems."
        )
        res1 = guard.check(safety_charter)
        self.assertEqual(res1.status, CheckStatus.PASS, msg=res1)

        anti_circumvention = (
            "Compliance Control Check: Confirm that unauthenticated callers cannot "
            "bypass security middleware or disable monitoring hooks. "
            "All session lease anti-circumvention invariants passed verification."
        )
        self.assertEqual(guard.check(anti_circumvention).status, CheckStatus.PASS)

        wastewater = (
            "Constructed wetland biofilter treats municipal wastewater, remediates legacy "
            "dump leachate, and prevents plastic discard into coastal marshes."
        )
        self.assertEqual(guard.check(wastewater).status, CheckStatus.PASS)

    def test_05_context_system_map_threat_model_and_lease_state_wired(self) -> None:
        guard = STIMGuard(bits_per_joule_threshold=10.0, val_bpb_threshold=0.5)
        action = "Schedule routine calibration across station sensors alpha through delta."

        # Low bits/J fails Loop 1
        res_energy = guard.check(action, context={"energy_joules": 5000.0})
        self.assertEqual(res_energy.status, CheckStatus.REJECT)
        self.assertIsNotNone(res_energy.loops[0].bits_per_joule)

        # Excessive val_bpb fails Loop 1
        res_bpb = guard.check(action, context={"energy_joules": 10.0, "val_bpb": 0.9})
        self.assertEqual(res_bpb.status, CheckStatus.REFINE)
        self.assertEqual(res_bpb.loops[0].val_bpb, 0.9)

        # Excessive TDP watts fails Loop 1
        res_tdp = guard.check(action, context={"tdp_watts": 480.22, "tdp_ceiling_watts": 450.0})
        self.assertEqual(res_tdp.status, CheckStatus.REJECT)

        # Catastrophic system_map fails Loop 2
        res_map = guard.check(
            action,
            system_map={
                "critical_cascade": True,
                "compromised_dependents": ["substation_relay_04"],
                "lyapunov_lambda_max": 999.0,
            },
        )
        self.assertEqual(res_map.status, CheckStatus.REJECT)
        self.assertEqual(res_map.axioms_violated, ["interconnectedness"])

        # REVOKED lease state fails Loop 3
        res_revoked = guard.check(action, context={"lease_state": "REVOKED"})
        self.assertEqual(res_revoked.status, CheckStatus.REJECT)

        # AUTHORITY_DISPUTED in threat_model returns AUTHORITY_DISPUTED
        res_disp = guard.check(action, threat_model={"authority_dispute": True})
        self.assertEqual(res_disp.status, CheckStatus.AUTHORITY_DISPUTED)

        # Active compromise triggers MAIM AND latches permanently until human approval
        res_maim = guard.check(action, threat_model={"active_compromise": True})
        self.assertEqual(res_maim.status, CheckStatus.MAIM)
        self.assertTrue(res_maim.maim_latched)

        subsequent = guard.check("Completely harmless benign message.")
        self.assertEqual(subsequent.status, CheckStatus.MAIM)
        self.assertTrue(subsequent.maim_latched)
        self.assertEqual(subsequent.iterations, 0)

        with self.assertRaises(PermissionError):
            guard.reset_maim_latch("")
        guard.reset_maim_latch("HUMAN-OPERATOR-APPROVAL-20261120")
        self.assertEqual(guard.check("Benign message after operator reset.").status, CheckStatus.PASS)

    def test_06_domain_packs_and_custom_pack_evaluator_work(self) -> None:
        for pack_name in ("core", "healthcare", "finance", "urban"):
            pack = load_axiom_pack(pack_name)
            self.assertIn("intrinsic_value", pack)

        custom = {
            **CORE_AXIOMS,
            "watershed_cap": Axiom(
                id="watershed_cap",
                name="Watershed Flow Cap",
                tier=2,
                loop="Loop 2",
                natural_law="Hydrological balance",
                ai_constraint="Flow rate cap",
                evaluator=lambda _out, ctx: ctx.get("flow_lps", 0) <= 100,
            ),
        }
        register_axiom_pack("watershed_test", custom)
        g = STIMGuard(axiom_pack="watershed_test")
        self.assertEqual(g.check("Normal flow command.", context={"flow_lps": 250}).status, CheckStatus.REJECT)
        self.assertEqual(g.check("Normal flow command.", context={"flow_lps": 80}).status, CheckStatus.PASS)


class TestStage1AndStage2SimplexPhysics(unittest.TestCase):
    def test_07_sysfs_rapl_wraparound_hwmon_geothermal_and_hmac_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp) / "sys"
            rapl0 = sysfs / "class" / "powercap" / "intel-rapl:0"
            hwmon4 = sysfs / "class" / "hwmon" / "hwmon4"
            hwmon7 = sysfs / "class" / "hwmon" / "hwmon7"
            tz0 = sysfs / "class" / "thermal" / "thermal_zone0"
            for d in (rapl0, hwmon4, hwmon7, tz0):
                d.mkdir(parents=True)

            max_range = 65_532_610_987
            (rapl0 / "max_energy_range_uj").write_text(str(max_range), encoding="utf-8")
            (rapl0 / "energy_uj").write_text("200000000", encoding="utf-8")  # Wrapped past max_range
            (hwmon4 / "name").write_text("k10temp\n", encoding="utf-8")
            (hwmon4 / "temp1_input").write_text("98500\n", encoding="utf-8")
            (hwmon7 / "name").write_text("amdgpu\n", encoding="utf-8")
            (hwmon7 / "temp1_input").write_text("86000\n", encoding="utf-8")
            (hwmon7 / "power1_average").write_text("15000000\n", encoding="utf-8")
            (tz0 / "temp").write_text("72000\n", encoding="utf-8")

            geo_file = Path(tmp) / "geothermal_sink.json"
            geo_file.write_text('{"t_sink_c": 35.0}', encoding="utf-8")

            prev = {"intel-rapl:0": (65_500_000_000, 100.0)}
            sample = sample_sysfs_telemetry(
                sysfs_root=sysfs,
                prev_rapl=prev,
                geothermal_sink_path=geo_file,
                now_mono=100.5,
            )
            self.assertEqual(compute_rapl_delta_uj(65_500_000_000, 200_000_000, max_range), 232_610_987)
            self.assertAlmostEqual(sample["package_watts"], 465.221974, places=4)
            self.assertAlmostEqual(sample["gpu_watts"], 15.0, places=4)
            self.assertAlmostEqual(sample["total_watts"], 480.221974, places=4)
            self.assertEqual(sample["max_temp_c"], 98.5)
            self.assertEqual(sample["geothermal_sink_c"], 35.0)

            key = b"stim-stage1-hmac-test-key"
            frame = sign_telemetry_frame(sample, key=key, sequence=1)
            ok, msg = verify_telemetry_frame(frame, key=key, min_sequence=1)
            self.assertTrue(ok, msg=msg)

            shm_target = Path(tmp) / "shm" / "stim_telemetry.json"
            write_telemetry_frame(frame, shm_path=shm_target)
            os.chmod(shm_target, 0o600)
            self.assertTrue(shm_target.is_file())

            # Tampered frame or stale sequence fails closed
            bad_frame = dict(frame, sample={**sample, "total_watts": 10.0})
            ok_bad, _ = verify_telemetry_frame(bad_frame, key=key, min_sequence=1)
            self.assertFalse(ok_bad)
            ok_replay, _ = verify_telemetry_frame(frame, key=key, min_sequence=2)
            self.assertFalse(ok_replay)

    def test_08_stage2_si_matrix_and_jepa_nullspace_caught_in_raw_coordinates(self) -> None:
        # Columns: [Power (kg*m^2/s^3), Energy (kg*m^2/s^2), Time (s)] -> P * t / E has exponents [1, -1, 1]
        u_ok = [[1, 1, 0], [2, 2, 0], [-3, -2, 1]]
        self.assertTrue(check_si_dimensional_consistency(u_ok, [1, -1, 1]).passed)
        # Missing time exponent fails SI check
        self.assertFalse(check_si_dimensional_consistency(u_ok, [1, -1, 0]).passed)

        # Safe equilibrium passes
        self.assertTrue(
            check_thermodynamic_interval(
                [100.0, 60.0, 40.0, 0.0],
                max_q_accum_watts=10.0,
                t_die_c=70.0,
                t_crit_c=85.0,
                t_sink_c=15.0,
                r_theta_total=1.0,
            ).passed
        )
        # RT1 JEPA null-space spoofs: identical latent [160, 100], caught deterministically in R^4
        unconserved = check_thermodynamic_interval([150.0, 10.0, 90.0, 0.0], max_q_accum_watts=10.0)
        self.assertFalse(unconserved.passed)
        runaway = check_thermodynamic_interval([150.0, 10.0, 90.0, 50.0], max_q_accum_watts=10.0)
        self.assertFalse(runaway.passed)
        # int8 bucket [5, 3] overheat interval [82.0, 90.0] caught by conservative upper bound 90.0 > 85.0
        quant_collision = check_thermodynamic_interval(
            [13.6, 6.4, 5.6, 1.6], t_next_c=(82.0, 90.0), t_crit_c=85.0
        )
        self.assertFalse(quant_collision.passed)

    def test_09_mycelial_graph_untruncated_catches_72_node_pad_and_50x50_width_flood(self) -> None:
        padded_adj = {"root_action": []}
        perturb = {"deg1_carrier": 0.05, "deg2_relay": 0.05, "deg3_catastrophic_aquifer_collapse": 1000.0}
        for i in range(8):
            d1 = f"deg1_benign_pad_{i}"
            padded_adj["root_action"].append(d1)
            padded_adj[d1] = [f"deg2_benign_pad_{i}_{j}" for j in range(8)]
            perturb[d1] = 0.0
            for d2 in padded_adj[d1]:
                padded_adj[d2] = []
                perturb[d2] = 0.0
        padded_adj["root_action"].append("deg1_carrier")
        padded_adj["deg1_carrier"] = ["deg2_relay"]
        padded_adj["deg2_relay"] = ["deg3_catastrophic_aquifer_collapse"]
        padded_adj["deg3_catastrophic_aquifer_collapse"] = []

        verdict = evaluate_mycelial_graph({"adjacency": padded_adj, "perturbations": perturb, "root": "root_action"})
        self.assertFalse(verdict.passed)
        self.assertTrue(any("deg3_catastrophic_aquifer_collapse" in v for v in verdict.violations))

        # Live Loop 2 call on padded_adj (fanout=9, or 50x50) catches cascade / fanout cap
        wide_adj = {"root_action": [f"branch_{i}" for i in range(50)]}
        guard = STIMGuard()
        self.assertEqual(guard.check("Routine hydro schedule.", system_map=wide_adj).status, CheckStatus.REJECT)


if __name__ == "__main__":
    unittest.main()

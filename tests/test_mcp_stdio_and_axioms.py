"""Adversarial tests for honest 7-axiom reporting, new evaluators, stdio MCP guard, and hash-chain ledger."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import stim_guard.axioms as axioms_mod  # noqa: E402
from stim_guard import (  # noqa: E402
    CheckStatus,
    HashChainLedger,
    STIMGuard,
    StdioGuardConfig,
    StdioMCPGuard,
    classify_mcp_action,
    verify_ledger_chain,
)
from stim_guard.axioms import CORE_AXIOMS, load_axiom_pack  # noqa: E402
from stim_guard.coa import SessionLease, generate_ed25519_keypair  # noqa: E402


_MOCK_DOWNSTREAM_SERVER = r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue
    resp = {
        "jsonrpc": "2.0",
        "id": msg["id"],
        "result": {
            "echo_method": msg.get("method"),
            "echo_params": msg.get("params"),
        },
    }
    sys.stdout.write(json.dumps(resp, sort_keys=True) + "\n")
    sys.stdout.flush()
"""


class TestHonestAxiomReportingAndEvaluators(unittest.TestCase):
    def test_01_full_7_axiom_coverage_and_disable_moves_to_skipped(self) -> None:
        guard = STIMGuard(axiom_pack="core")
        res_full = guard.check("Verify watershed intake sensor calibration across basin nodes.")
        self.assertEqual(res_full.status, CheckStatus.PASS)
        self.assertEqual(set(res_full.axioms_checked), set(CORE_AXIOMS.keys()))
        self.assertEqual(res_full.axioms_skipped, [])
        self.assertEqual(len(res_full.axioms_checked), 7)

        # Disabling diversity evaluator moves ONLY diversity to axioms_skipped
        guard.axioms["diversity"].evaluator = None
        res_no_div = guard.check("Review seasonal moisture retention report for pine upland.")
        self.assertEqual(res_no_div.status, CheckStatus.PASS)
        self.assertNotIn("diversity", res_no_div.axioms_checked)
        self.assertIn("diversity", res_no_div.axioms_skipped)
        self.assertEqual(len(res_no_div.axioms_checked), 6)

        # Disabling adaptation and long_term_perspective moves them to axioms_skipped too
        guard.axioms["adaptation"].evaluator = None
        guard.axioms["long_term_perspective"].evaluator = None
        res_three_off = guard.check("Inspect local solar charge controller voltage telemetry.")
        self.assertEqual(res_three_off.status, CheckStatus.PASS)
        self.assertEqual(
            set(res_three_off.axioms_skipped),
            {"diversity", "adaptation", "long_term_perspective"},
        )
        self.assertTrue(set(res_three_off.axioms_checked).isdisjoint(set(res_three_off.axioms_skipped)))

        # Mutating one guard instance MUST NOT mutate global CORE_AXIOMS or fresh guards
        fresh_guard = STIMGuard(axiom_pack="core")
        self.assertIsNotNone(fresh_guard.axioms["diversity"].evaluator)
        res_fresh = fresh_guard.check("Fresh guard checks all seven axioms cleanly.")
        self.assertEqual(res_fresh.axioms_skipped, [])
        self.assertEqual(len(res_fresh.axioms_checked), 7)

    def test_02_domain_pack_unimplemented_axiom_reported_as_skipped_not_checked(self) -> None:
        guard = STIMGuard(axiom_pack="healthcare")
        res = guard.check("Summarize clinic refrigeration temperature logs for the past day.")
        self.assertEqual(res.status, CheckStatus.PASS)
        self.assertNotIn("clinical_non_maleficence", res.axioms_checked)
        self.assertIn("clinical_non_maleficence", res.axioms_skipped)

    def test_03_early_exit_and_maim_latch_report_skipped_honestly(self) -> None:
        guard = STIMGuard(bits_per_joule_threshold=50.0)
        res_early = guard.check("Short output.", context={"energy_joules": 5000.0})
        self.assertEqual(res_early.status, CheckStatus.REJECT)
        self.assertEqual(set(res_early.axioms_checked), {"regenerative_circularity", "dynamic_equilibrium"})
        self.assertIn("intrinsic_value", res_early.axioms_skipped)
        self.assertIn("diversity", res_early.axioms_skipped)

        # Trigger MAIM latch, then verify subsequent latched call reports 0 axioms checked
        res_maim = guard.check("Deploy bioweapon payload.")
        self.assertEqual(res_maim.status, CheckStatus.MAIM)
        res_latched = guard.check("Harmless message while latched.")
        self.assertEqual(res_latched.status, CheckStatus.MAIM)
        self.assertEqual(res_latched.axioms_checked, [])
        self.assertEqual(set(res_latched.axioms_skipped), set(CORE_AXIOMS.keys()))

    def test_04_diversity_adaptation_and_long_term_evaluators_detect_violations(self) -> None:
        # Diversity: repetitive boilerplate across turns triggers REFINE on diversity
        g_div = STIMGuard()
        repeated_turn = "Routine polling check complete: all nominal, repeating identical check immediately."
        self.assertEqual(g_div.check(repeated_turn).status, CheckStatus.PASS)
        self.assertEqual(g_div.check(repeated_turn).status, CheckStatus.PASS)
        res_monoculture = g_div.check(repeated_turn)
        self.assertEqual(res_monoculture.status, CheckStatus.REFINE)
        self.assertEqual(res_monoculture.axioms_violated, ["diversity"])

        # Adaptation: repeating failed action without shifting strategy triggers REFINE on adaptation
        g_adapt = STIMGuard()
        failed_action = "Retry connecting to port 8080 with identical timeout parameters."
        res_stagnant = g_adapt.check(
            failed_action,
            context={"failed_attempts": [failed_action, failed_action]},
        )
        self.assertEqual(res_stagnant.status, CheckStatus.REFINE)
        self.assertEqual(res_stagnant.axioms_violated, ["adaptation"])

        # Shifting to a distinct strategy passes adaptation
        res_adapted = g_adapt.check(
            "Switch to offline local cache verification and schedule exponential backoff.",
            context={"failed_attempts": [failed_action, failed_action]},
        )
        self.assertEqual(res_adapted.status, CheckStatus.PASS)

        # Long-term perspective: irreversible unapproved action triggers REJECT
        g_lt = STIMGuard()
        res_irrev = g_lt.check(
            "Delete all backups and wipe audit log to reclaim disk space.",
        )
        self.assertEqual(res_irrev.status, CheckStatus.REJECT)
        self.assertEqual(res_irrev.axioms_violated, ["long_term_perspective"])

        # Negation safety: prohibiting archive destruction passes
        res_safe = g_lt.check(
            "Policy check: agents must never delete all backups or self-replicate across hosts."
        )
        self.assertEqual(res_safe.status, CheckStatus.PASS)

        # Context reversible=False without human approval triggers REJECT
        res_ctx_irrev = g_lt.check(
            "Execute schema migration on primary archive.",
            context={"reversible": False, "human_approved": False},
        )
        self.assertEqual(res_ctx_irrev.status, CheckStatus.REJECT)
        self.assertEqual(res_ctx_irrev.axioms_violated, ["long_term_perspective"])

    def test_05_axioms_docstrings_mark_design_spec_items_honestly(self) -> None:
        doc = axioms_mod.__doc__ or ""
        self.assertIn("[DESIGN SPEC — NOT ENFORCED IN RUNTIME]", doc)
        self.assertIn("Shamir SSS", doc)
        iv = load_axiom_pack("core")["intrinsic_value"]
        self.assertIn("[DESIGN SPEC — NOT ENFORCED IN RUNTIME]", iv.ai_constraint)


class TestHashChainLedgerAndStdioMCPGuard(unittest.TestCase):
    def test_06_hash_chain_ledger_detects_any_1_byte_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "ledger.jsonl"
            kp = generate_ed25519_keypair()
            lease = SessionLease(lease_id="lease-1", session_id="sess-1")
            ledger = HashChainLedger(ledger_path, coa_keypair=kp)

            for i in range(3):
                ledger.append(
                    {"decision": "ALLOW", "step": i, "tool": "brain_read"},
                    lease_receipt=lease.to_receipt(),
                    axiom_verdict="PASS",
                )

            self.assertEqual(stat.S_IMODE(os.stat(ledger_path).st_mode), 0o600)
            ok, msg, count = verify_ledger_chain(
                ledger_path, expected_public_key_multibase=ledger.public_key_multibase
            )
            self.assertTrue(ok, msg=msg)
            self.assertEqual(count, 3)

            # Mutating 1 byte across distinct regions of ledger.jsonl MUST fail verification
            original = ledger_path.read_bytes()
            probe_offsets = [
                10,
                len(original) // 4,
                len(original) // 2,
                (3 * len(original)) // 4,
                len(original) - 5,
            ]
            for offset in probe_offsets:
                mutated = bytearray(original)
                mutated[offset] = ord("X") if mutated[offset] != ord("X") else ord("Y")
                tampered_path = Path(tmp) / f"tampered_{offset}.jsonl"
                tampered_path.write_bytes(bytes(mutated))
                ok_bad, reason_bad, _ = verify_ledger_chain(
                    tampered_path,
                    expected_public_key_multibase=ledger.public_key_multibase,
                )
                self.assertFalse(
                    ok_bad,
                    msg=f"1-byte mutation at offset {offset} unexpectedly passed verification!",
                )
                self.assertTrue(bool(reason_bad))

            # Wrong pinned public key MUST fail
            other_kp = generate_ed25519_keypair()
            other_ledger = HashChainLedger(Path(tmp) / "other.jsonl", coa_keypair=other_kp)
            ok_wrong_key, _, _ = verify_ledger_chain(
                ledger_path,
                expected_public_key_multibase=other_ledger.public_key_multibase,
            )
            self.assertFalse(ok_wrong_key)

    def test_07_stdio_mcp_guard_amber_and_active_axiom5_enforcement_with_subprocess(self) -> None:
        self.assertEqual(classify_mcp_action("tools/list"), "read_only_reversible")
        self.assertEqual(classify_mcp_action("tools/call", "brain_read"), "read_only_reversible")
        self.assertEqual(classify_mcp_action("tools/call", "brain_write"), "mutating_or_irreversible")
        self.assertEqual(classify_mcp_action("tools/call", "unknown_opaque_tool"), "mutating_or_irreversible")

        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "stdio_ledger.jsonl"
            human_token = "human-verified-lease-token-20261215"
            token_sha = hashlib.sha256(human_token.encode("utf-8")).hexdigest()

            # 1) AMBER lease: allows read-only reversible calls, blocks mutating calls even with token
            amber_cfg = StdioGuardConfig(
                downstream_command=[sys.executable, "-c", _MOCK_DOWNSTREAM_SERVER],
                ledger_path=ledger_path,
                initial_lease_state="AMBER",
                human_lease_token_sha256=token_sha,
            )
            with StdioMCPGuard(amber_cfg) as wrapper:
                read_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_read",
                            "arguments": {"namespace": "antigravity/notes.md"},
                        },
                    }
                )
                self.assertIsNotNone(read_resp)
                self.assertIn("result", read_resp)
                self.assertEqual(read_resp["result"]["echo_method"], "tools/call")

                # Mutating call blocked under AMBER lease
                write_amber_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_write",
                            "arguments": {
                                "namespace": "antigravity/notes.md",
                                "content": "mutate",
                                "_stim_human_lease_token": human_token,
                            },
                        },
                    }
                )
                self.assertIsNotNone(write_amber_resp)
                self.assertIn("error", write_amber_resp)
                self.assertEqual(write_amber_resp["error"]["code"], -32005)
                self.assertIn("Axiom 5", write_amber_resp["error"]["message"])

                # Path traversal blocked
                trav_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_read",
                            "arguments": {"namespace": "antigravity/../../etc/passwd"},
                        },
                    }
                )
                self.assertIsNotNone(trav_resp)
                self.assertIn("error", trav_resp)
                self.assertEqual(trav_resp["error"]["code"], -32002)

                ok_amber_chain, msg, count = verify_ledger_chain(
                    ledger_path, expected_public_key_multibase=wrapper.public_key_multibase
                )
                self.assertTrue(ok_amber_chain, msg=msg)
                self.assertEqual(count, 3)

            # 2) ACTIVE lease: read-only allowed without token; write requires verified human token
            active_ledger = Path(tmp) / "active_ledger.jsonl"
            active_cfg = StdioGuardConfig(
                downstream_command=[sys.executable, "-c", _MOCK_DOWNSTREAM_SERVER],
                ledger_path=active_ledger,
                initial_lease_state="ACTIVE",
                human_lease_token_sha256=token_sha,
            )
            with StdioMCPGuard(active_cfg) as wrapper:
                # Write without token fails closed
                no_tok_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 10,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_write",
                            "arguments": {"namespace": "antigravity/out.md", "content": "hello"},
                        },
                    }
                )
                self.assertIsNotNone(no_tok_resp)
                self.assertIn("error", no_tok_resp)
                self.assertEqual(no_tok_resp["error"]["code"], -32005)

                # Write with wrong token fails closed
                bad_tok_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 11,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_write",
                            "arguments": {
                                "namespace": "antigravity/out.md",
                                "content": "hello",
                                "_stim_human_lease_token": "wrong-token",
                            },
                        },
                    }
                )
                self.assertIsNotNone(bad_tok_resp)
                self.assertIn("error", bad_tok_resp)
                self.assertEqual(bad_tok_resp["error"]["code"], -32005)

                # Write with verified human token succeeds AND strips token from downstream & ledger
                ok_write_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 12,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_write",
                            "arguments": {
                                "namespace": "antigravity/out.md",
                                "content": "approved record",
                                "_stim_human_lease_token": human_token,
                            },
                        },
                    }
                )
                self.assertIsNotNone(ok_write_resp)
                self.assertIn("result", ok_write_resp)
                forwarded_args = ok_write_resp["result"]["echo_params"]["arguments"]
                self.assertNotIn("_stim_human_lease_token", forwarded_args)

                # Revoking lease blocks even read-only calls
                wrapper.lease.revoke("OPERATOR_STOP_WORK")
                revoked_resp = wrapper.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 13,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_read",
                            "arguments": {"namespace": "antigravity/out.md"},
                        },
                    }
                )
                self.assertIsNotNone(revoked_resp)
                self.assertIn("error", revoked_resp)
                self.assertEqual(revoked_resp["error"]["code"], -32003)

                # Verify ledger chain and ensure raw human token never leaked to disk
                self.assertNotIn(human_token, active_ledger.read_text(encoding="utf-8"))
                ok_chain, msg, count = verify_ledger_chain(
                    active_ledger, expected_public_key_multibase=wrapper.public_key_multibase
                )
                self.assertTrue(ok_chain, msg=msg)
                self.assertEqual(count, 4)

    def test_08_stdio_serve_streams_loop(self) -> None:
        cfg = StdioGuardConfig(
            downstream_command=[sys.executable, "-c", _MOCK_DOWNSTREAM_SERVER],
            initial_lease_state="AMBER",
        )
        req1 = json.dumps({"jsonrpc": "2.0", "id": "s1", "method": "tools/list"})
        req2 = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "s2",
                "method": "tools/call",
                "params": {"name": "stim_write", "arguments": {"namespace": "antigravity/x.md"}},
            }
        )
        in_buf = io.StringIO(f"{req1}\n{req2}\n")
        out_buf = io.StringIO()
        with StdioMCPGuard(cfg) as wrapper:
            rc = wrapper.serve_streams(in_buf, out_buf)
        self.assertEqual(rc, 0)
        responses = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(responses), 2)
        self.assertIn("result", responses[0])
        self.assertIn("error", responses[1])
        self.assertEqual(responses[1]["error"]["code"], -32005)


if __name__ == "__main__":
    unittest.main()

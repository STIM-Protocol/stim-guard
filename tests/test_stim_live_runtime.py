"""Live runtime tests for Stage 1 telemetry daemon, SessionLease, Ed25519 CoA, and STIMSimplexProxy."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from stim_guard.coa import (
    SessionLease,
    canonical_manifest_sha256,
    compute_merkle_root,
    generate_ed25519_keypair,
    issue_coa,
    verify_coa_offline,
)
from stim_guard.proxy import ProxyConfig, STIMSimplexProxy, is_safe_namespace_target
from stim_guard.telemetry_daemon import TelemetryPoller, poll_telemetry_socket


def _make_synthetic_sysfs(root: Path, temp_millic: int = 48000, power_microw: int = 35_000_000) -> Path:
    hwmon = root / "class" / "hwmon" / "hwmon0"
    hwmon.mkdir(parents=True, exist_ok=True)
    (hwmon / "name").write_text("k10temp\n", encoding="utf-8")
    (hwmon / "temp1_input").write_text(f"{temp_millic}\n", encoding="utf-8")
    (hwmon / "power1_input").write_text(f"{power_microw}\n", encoding="utf-8")
    return hwmon


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, token: str | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5.0) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        with err:
            return int(err.code), json.loads(err.read().decode("utf-8"))


class _RecordingUpstream:
    def __init__(self) -> None:
        self.received = []
        self._httpd = None
        self._thread = None

    @property
    def url(self) -> str:
        assert self._httpd is not None
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/mcp"

    def __enter__(self):
        parent = self

        class _H(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(n).decode("utf-8"))
                parent.received.append(payload)
                resp = json.dumps({"jsonrpc": "2.0", "id": payload.get("id"), "result": {"upstream": "ok"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        self._httpd = HTTPServer(("127.0.0.1", 0), _H)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread:
            self._thread.join(timeout=2.0)


class TestLiveSTIMRuntime(unittest.TestCase):
    def test_01_live_host_telemetry_poller_0600_socket_and_hmac(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sock_path = tmp_path / "stim_tel.sock"
            shm_path = tmp_path / "stim_tel.json"
            hmac_key = secrets.token_bytes(32)

            with TelemetryPoller(
                hmac_key=hmac_key,
                socket_path=sock_path,
                shm_path=shm_path,
                sysfs_root=Path("/sys"),
                interval_seconds=0.1,
            ):
                sock_mode = stat.S_IMODE(os.stat(sock_path).st_mode)
                shm_mode = stat.S_IMODE(os.stat(shm_path).st_mode)
                self.assertEqual(sock_mode, 0o600)
                self.assertEqual(shm_mode, 0o600)

                frame = poll_telemetry_socket(sock_path, hmac_key=hmac_key, min_sequence=1)
                self.assertGreaterEqual(frame["sequence"], 1)
                self.assertIn("sample", frame)
                self.assertIsNotNone(frame["sample"].get("timestamp_utc"))

                with self.assertRaises(ValueError):
                    poll_telemetry_socket(sock_path, hmac_key=b"wrong-key-0123456789", min_sequence=1)

            self.assertFalse(sock_path.exists())

    def test_02_session_lease_monotonic_revocation_and_coa_roundtrip(self):
        priv, pub = generate_ed25519_keypair()
        lease = SessionLease(lease_id="l1", session_id="s1", max_temp_c=85.0, max_watts=100.0, max_flops_budget=1000)

        self.assertEqual(lease.evaluate_telemetry({"max_temp_c": 52.0, "total_watts": 35.0}, sequence=1), "ACTIVE")
        ok, _ = lease.consume_flops(400)
        self.assertTrue(ok)

        manifest = {"schema": "leo-handoff-v1", "files": [{"path": "a.md", "sha256": hashlib.sha256(b"a").hexdigest()}]}
        coa = issue_coa(private_key_raw=priv, public_key_raw=pub, lease_receipt=lease.to_receipt(), manifest=manifest)
        ok_coa, msg = verify_coa_offline(
            coa,
            expected_manifest_sha256=canonical_manifest_sha256(manifest),
            require_active_lease=True,
        )
        self.assertTrue(ok_coa, msg)

        # Tamper detection
        tampered = json.loads(json.dumps(coa))
        tampered["credentialSubject"]["artifactCount"] = 99
        ok_tamper, _ = verify_coa_offline(tampered)
        self.assertFalse(ok_tamper)

        # Thermal runaway triggers monotonic REVOKED that stays REVOKED even if temp drops
        self.assertEqual(lease.evaluate_telemetry({"max_temp_c": 98.5, "total_watts": 45.0}, sequence=2), "REVOKED")
        self.assertEqual(lease.evaluate_telemetry({"max_temp_c": 40.0, "total_watts": 10.0}, sequence=3), "REVOKED")
        self.assertFalse(lease.is_executable())

        revoked_coa = issue_coa(private_key_raw=priv, public_key_raw=pub, lease_receipt=lease.to_receipt(), manifest=manifest)
        ok_revoked, _ = verify_coa_offline(revoked_coa, require_active_lease=True)
        self.assertFalse(ok_revoked)

    def test_03_merkle_root_deterministic(self):
        d1 = hashlib.sha256(b"one").hexdigest()
        d2 = hashlib.sha256(b"two").hexdigest()
        d3 = hashlib.sha256(b"three").hexdigest()
        self.assertEqual(compute_merkle_root([d1, d2, d3]), compute_merkle_root([d1, d2, d3]))
        self.assertNotEqual(compute_merkle_root([d1, d2]), compute_merkle_root([d2, d1]))

    def test_04_proxy_fail_closed_auth_traversal_flops_and_thermal_halt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sysfs = tmp_path / "sys"
            hwmon = _make_synthetic_sysfs(sysfs, temp_millic=55000, power_microw=40_000_000)
            sock_path = tmp_path / "proxy_tel.sock"
            ledger_path = tmp_path / "evidence.jsonl"
            alert_path = tmp_path / "halt_alert.json"
            hmac_key = secrets.token_bytes(32)
            raw_token = "stim-test-bearer-" + secrets.token_hex(8)
            token_sha = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

            # Non-loopback host MUST fail config validation
            with self.assertRaises(ValueError):
                ProxyConfig(auth_token_sha256=token_sha, listen_host="0.0.0.0")

            with TelemetryPoller(hmac_key=hmac_key, socket_path=sock_path, sysfs_root=sysfs, interval_seconds=0.05) as poller, _RecordingUpstream() as upstream:
                cfg = ProxyConfig(
                    auth_token_sha256=token_sha,
                    listen_host="127.0.0.1",
                    listen_port=0,
                    upstream_url=upstream.url,
                    telemetry_socket_path=sock_path,
                    telemetry_hmac_key=hmac_key,
                    t_crit_c=85.0,
                    max_watts=150.0,
                    max_flops_budget=2_000_000,
                    flops_per_byte=100,
                    ledger_path=ledger_path,
                    alert_receipt_path=alert_path,
                )
                with STIMSimplexProxy(cfg) as proxy:
                    # Unauthenticated rejected (401)
                    code, _ = _http_json(proxy.base_url + "/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                    self.assertEqual(code, 401)

                    # Traversal rejected (403)
                    code, _ = _http_json(
                        proxy.base_url + "/mcp",
                        method="POST",
                        token=raw_token,
                        body={
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "tools/call",
                            "params": {"name": "brain_read", "arguments": {"namespace": "antigravity/../../etc/passwd"}},
                        },
                    )
                    self.assertEqual(code, 403)
                    self.assertEqual(len(upstream.received), 0)

                    # Valid call forwarded cleanly and CoA endpoint works
                    code, resp = _http_json(
                        proxy.base_url + "/mcp",
                        method="POST",
                        token=raw_token,
                        body={
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {"name": "brain_search", "arguments": {"namespace": "antigravity/notes", "query": "ok"}},
                        },
                    )
                    self.assertEqual(code, 200)
                    self.assertEqual(resp["result"]["upstream"], "ok")
                    self.assertEqual(len(upstream.received), 1)

                    code, coa_doc = _http_json(proxy.base_url + "/stim/coa", token=raw_token)
                    self.assertEqual(code, 200)
                    ok_coa, msg = verify_coa_offline(coa_doc, expected_public_key_multibase=proxy.public_key_multibase)
                    self.assertTrue(ok_coa, msg)

                    # Drive synthetic thermal spike -> poller + proxy MUST halt with REVOKED + alert receipt
                    (hwmon / "temp1_input").write_text("98500\n", encoding="utf-8")
                    poller.poll_once()

                    code, halt_resp = _http_json(
                        proxy.base_url + "/mcp",
                        method="POST",
                        token=raw_token,
                        body={"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
                    )
                    self.assertEqual(code, 503)
                    self.assertEqual(halt_resp["error"]["data"]["lease"]["state"], "REVOKED")
                    self.assertTrue(alert_path.exists())
                    self.assertEqual(len(upstream.received), 1)

            self.assertTrue(ledger_path.exists())
            self.assertEqual(stat.S_IMODE(os.stat(ledger_path).st_mode), 0o600)

    def test_05_namespace_traversal_variants(self):
        ns = frozenset({"antigravity", "ARBORETUM/Active"})
        self.assertTrue(is_safe_namespace_target("antigravity/notes.md", ns)[0])
        self.assertFalse(is_safe_namespace_target("antigravity/%2e%2e/secret", ns)[0])
        self.assertFalse(is_safe_namespace_target("/etc/passwd", ns)[0])
        self.assertFalse(is_safe_namespace_target("UNDERSTORY/STIM", ns)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

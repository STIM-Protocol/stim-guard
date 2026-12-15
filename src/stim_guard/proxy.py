"""Out-of-process STIM Simplex Enforcement Proxy (Edge Governance Gateway).

Enforces fail-closed governance across HTTP/JSON-RPC MCP requests:
- Loopback-only listener binding (SSB-01) and constant-time SHA-256 Bearer auth
- Live Stage 1 hardware sysfs telemetry polling with freshness, thermal, and TDP bounds
- TLA+-bounded monotonic ``SessionLease`` enforcement & stop-work ``REVOKED`` halts
- Byte-proportional FLOPs accounting
- Capability scope enforcement and traversal-safe namespace binding
- Stage 2 ``STIMGuard`` cognitive/physics axiom gating
- Cryptographic SHA-256 read-back + HMAC evidence ledger and Ed25519 CoA endpoints
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import posixpath
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from .coa import (
    SessionLease,
    generate_ed25519_keypair,
    issue_coa,
    public_key_to_multibase,
)
from .guard import STIMGuard
from .result import CheckStatus
from .telemetry_daemon import TelemetryPoller, poll_telemetry_socket
from .telemetry_sidecar import verify_telemetry_frame

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_PATH_KEYS = frozenset({"namespace", "path", "file_path", "target_path", "collection", "uri"})
DEFAULT_CAPABILITY_SCOPES: FrozenSet[str] = frozenset(
    {
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
        "brain_search",
        "brain_read",
        "brain_list",
        "brain_write",
        "stim_write",
        "stim_check",
    }
)
READ_ONLY_CAPABILITY_SCOPES: FrozenSet[str] = frozenset(
    {
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
        "brain_search",
        "brain_read",
        "brain_list",
        "stim_check",
    }
)


def _is_loopback_host(host: str) -> bool:
    cleaned = host.strip().lower()
    if cleaned in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _validate_sha256_hex(digest: Optional[str], label: str) -> str:
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError(f"{label} must be a 64-character SHA-256 hex digest")
    int(digest, 16)
    return digest.lower()


def is_safe_namespace_target(raw_target: str, allowed_namespaces: FrozenSet[str]) -> Tuple[bool, str]:
    """Validate namespace/path argument against traversal escapes and allowlist."""
    if not isinstance(raw_target, str) or not raw_target.strip():
        return False, "Empty namespace or path"

    # Reject URL encoding, backslashes, or NUL bytes before normalization.
    if "\x00" in raw_target or "\\" in raw_target:
        return False, "Illegal control or backslash character in target"
    decoded = urllib.parse.unquote(raw_target)
    if "\x00" in decoded or "\\" in decoded:
        return False, "Illegal encoded character in target"
    for candidate in (raw_target, decoded):
        if candidate.startswith("/"):
            return False, "Absolute paths are forbidden in namespace targets"
        parts = [p for p in candidate.split("/") if p]
        if any(part == ".." for part in parts):
            return False, "Parent traversal ('..') is forbidden"

    normalized = posixpath.normpath(decoded).lstrip("./")
    if normalized.startswith("..") or normalized == ".":
        return False, "Normalized path escapes root"

    for ns in allowed_namespaces:
        prefix = ns.strip("/")
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return True, normalized

    return False, f"Namespace '{normalized}' outside allowed namespaces"


def _extract_candidate_paths(obj: Any) -> List[str]:
    found: List[str] = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key in _PATH_KEYS and isinstance(val, str):
                found.append(val)
            else:
                found.extend(_extract_candidate_paths(val))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_extract_candidate_paths(item))
    return found


def _append_verified_ledger_entry(
    ledger_path: Path,
    event: Dict[str, Any],
    hmac_key: bytes,
    lock: threading.Lock,
) -> Dict[str, Any]:
    """Append SSB-05 hash-chained HMAC entry, fsync, and verify written SHA-256."""
    with lock:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        prev_sha = "0" * 64
        seq = 1
        if ledger_path.exists():
            lines = [
                ln
                for ln in ledger_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            if lines:
                last = json.loads(lines[-1])
                prev_sha = str(last.get("entry_sha256", prev_sha))
                seq = int(last.get("sequence", len(lines))) + 1

        timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        canonical_payload = json.dumps(event, sort_keys=True, separators=(",", ":"))
        content_sha256 = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()
        chain_material = f"{seq}:{timestamp_utc}:{prev_sha}:{content_sha256}"
        entry_sha = hashlib.sha256(chain_material.encode("utf-8")).hexdigest()
        sig = hmac.new(hmac_key, chain_material.encode("utf-8"), hashlib.sha256).hexdigest()

        envelope = {
            "sequence": seq,
            "timestamp_utc": timestamp_utc,
            "prev_entry_sha256": prev_sha,
            "content_sha256": content_sha256,
            "entry_sha256": entry_sha,
            "entry_hmac_sha256": sig,
            "payload": event,
        }
        serialized = json.dumps(envelope, sort_keys=True) + "\n"
        line_bytes = serialized.encode("utf-8")
        expected_line_hash = hashlib.sha256(line_bytes).hexdigest()

        fd = os.open(ledger_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.chmod(ledger_path, 0o600)
            os.write(fd, line_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)

        persisted_lines = ledger_path.read_text(encoding="utf-8").splitlines(keepends=True)
        if not persisted_lines:
            raise IOError("Evidence ledger empty after write")
        observed_line_hash = hashlib.sha256(persisted_lines[-1].encode("utf-8")).hexdigest()
        if observed_line_hash != expected_line_hash:
            raise IOError("Evidence ledger SHA-256 read-back verification failed")
        return envelope


@dataclass
class ProxyConfig:
    """Configuration for ``STIMSimplexProxy``."""

    auth_token_sha256: str
    read_only_token_sha256: Optional[str] = None
    listen_host: str = "127.0.0.1"
    listen_port: int = 0
    upstream_url: Optional[str] = None
    capability_scopes: FrozenSet[str] = DEFAULT_CAPABILITY_SCOPES
    read_only_scopes: FrozenSet[str] = READ_ONLY_CAPABILITY_SCOPES
    allowed_namespaces: FrozenSet[str] = frozenset({"antigravity", "ARBORETUM/Active"})
    telemetry_socket_path: Optional[Path] = None
    telemetry_hmac_key: Optional[bytes] = None
    max_telemetry_age_seconds: float = 10.0
    t_crit_c: float = 95.0
    max_watts: float = 250.0
    max_flops_budget: int = 10_000_000_000
    flops_per_byte: int = 1000
    lease_ttl_seconds: float = 3600.0
    ledger_path: Optional[Path] = None
    ledger_hmac_key: Optional[bytes] = None
    alert_receipt_path: Optional[Path] = None
    max_request_bytes: int = 1_048_576
    session_id: str = field(default_factory=lambda: f"stim-session-{secrets.token_hex(6)}")
    lease_id: str = field(default_factory=lambda: f"stim-lease-{secrets.token_hex(6)}")

    def __post_init__(self) -> None:
        if not _is_loopback_host(self.listen_host):
            raise ValueError(
                f"SSB-01 forbids non-loopback proxy listen_host: {self.listen_host}"
            )
        self.auth_token_sha256 = _validate_sha256_hex(
            self.auth_token_sha256, "auth_token_sha256"
        )
        if self.read_only_token_sha256 is not None:
            self.read_only_token_sha256 = _validate_sha256_hex(
                self.read_only_token_sha256, "read_only_token_sha256"
            )
        if self.upstream_url is not None:
            parsed = urllib.parse.urlparse(self.upstream_url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError(f"Invalid upstream_url: {self.upstream_url}")
            if not _is_loopback_host(parsed.hostname):
                raise ValueError(
                    f"SSB-01 forbids forwarding to non-loopback upstream: {parsed.hostname}"
                )
        if self.telemetry_socket_path is not None:
            self.telemetry_socket_path = Path(self.telemetry_socket_path)
        if self.ledger_path is not None:
            self.ledger_path = Path(self.ledger_path)
            if self.ledger_hmac_key is None:
                self.ledger_hmac_key = secrets.token_bytes(32)
        if self.alert_receipt_path is not None:
            self.alert_receipt_path = Path(self.alert_receipt_path)


class STIMSimplexProxy:
    """Thread-safe out-of-process HTTP/JSON-RPC STIM governance proxy."""

    def __init__(
        self,
        config: ProxyConfig,
        *,
        telemetry_poller: Optional[TelemetryPoller] = None,
        guard: Optional[STIMGuard] = None,
        coa_keypair: Optional[Tuple[bytes, bytes]] = None,
    ) -> None:
        self.config = config
        self.telemetry_poller = telemetry_poller
        self.guard = guard or STIMGuard(axiom_pack="core", verbose=False)
        self._priv_key, self._pub_key = coa_keypair or generate_ed25519_keypair()
        self.public_key_multibase = public_key_to_multibase(self._pub_key)

        self.lease = SessionLease(
            lease_id=config.lease_id,
            session_id=config.session_id,
            max_temp_c=config.t_crit_c,
            max_watts=config.max_watts,
            max_flops_budget=config.max_flops_budget,
            ttl_seconds=config.lease_ttl_seconds,
        )
        self._state_lock = threading.Lock()
        self._ledger_lock = threading.Lock()
        self._min_seq = 1
        self._latest_telemetry_frame: Optional[Dict[str, Any]] = None
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def server_address(self) -> Tuple[str, int]:
        if self._httpd is None:
            raise RuntimeError("Proxy server is not started")
        host, port = self._httpd.server_address[:2]
        return str(host), int(port)

    @property
    def base_url(self) -> str:
        host, port = self.server_address
        return f"http://{host}:{port}"

    def _record_ledger(self, event: Dict[str, Any]) -> None:
        if self.config.ledger_path is None:
            return
        assert self.config.ledger_hmac_key is not None
        _append_verified_ledger_entry(
            self.config.ledger_path, event, self.config.ledger_hmac_key, self._ledger_lock
        )

    def _emit_halt_alert(self, reason: str, frame: Optional[Dict[str, Any]]) -> None:
        if self.config.alert_receipt_path is None:
            return
        self.config.alert_receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt = {
            "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "event": "STIM_SIMPLEX_HALT",
            "lease_id": self.lease.lease_id,
            "session_id": self.lease.session_id,
            "lease_state": self.lease.state,
            "reason": reason,
            "telemetry_sequence": frame.get("sequence") if frame else None,
        }
        tmp = self.config.alert_receipt_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.config.alert_receipt_path)

    def _authenticate(self, headers: Any) -> Optional[str]:
        """Verify Bearer token via constant-time SHA-256 digest and return principal role."""
        auth = headers.get("Authorization", "")
        if not isinstance(auth, str) or not auth.startswith("Bearer "):
            return None
        token = auth[len("Bearer ") :].strip()
        if not token:
            return None
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        if hmac.compare_digest(digest, self.config.auth_token_sha256):
            return "full"
        if self.config.read_only_token_sha256 and hmac.compare_digest(
            digest, self.config.read_only_token_sha256
        ):
            return "read_only"
        return None

    def _acquire_and_check_telemetry(self) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        frame: Optional[Dict[str, Any]] = None
        try:
            if self.config.telemetry_socket_path is not None:
                with self._state_lock:
                    min_seq = self._min_seq
                frame = poll_telemetry_socket(
                    self.config.telemetry_socket_path,
                    hmac_key=self.config.telemetry_hmac_key,
                    min_sequence=min_seq,
                )
            elif self.telemetry_poller is not None:
                frame = self.telemetry_poller.poll_once()
                if self.config.telemetry_hmac_key is not None:
                    with self._state_lock:
                        min_seq = self._min_seq
                    ok, reason = verify_telemetry_frame(
                        frame, key=self.config.telemetry_hmac_key, min_sequence=min_seq
                    )
                    if not ok:
                        return False, f"TELEMETRY_VERIFICATION_FAILED: {reason}", None
            else:
                return False, "TELEMETRY_UNAVAILABLE: no socket or poller configured", None
        except Exception as exc:
            return False, f"TELEMETRY_POLL_FAILED: {exc}", None

        sample = frame.get("sample", {})
        ts_utc = sample.get("timestamp_utc")
        if ts_utc:
            try:
                sample_dt = datetime.strptime(ts_utc, "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc
                )
                age = abs((datetime.now(timezone.utc) - sample_dt).total_seconds())
                if age > self.config.max_telemetry_age_seconds:
                    return False, f"TELEMETRY_STALE: age={age:.1f}s", frame
            except ValueError:
                return False, "TELEMETRY_MALFORMED_TIMESTAMP", frame

        seq = int(frame.get("sequence", 0))
        with self._state_lock:
            self._min_seq = max(self._min_seq, seq)
            self._latest_telemetry_frame = frame

        state = self.lease.evaluate_telemetry(sample, sequence=seq)
        if state in ("REVOKED", "EXPIRED"):
            reason = self.lease.revocation_reason or state
            self._emit_halt_alert(reason, frame)
            return False, reason, frame
        return True, "OK", frame

    def build_current_coa(
        self,
        *,
        manifest: Optional[Dict[str, Any]] = None,
        axiom_verdict: Optional[str] = None,
        extra_claims: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._state_lock:
            frame = self._latest_telemetry_frame
        verdict = axiom_verdict or ("PASS" if self.lease.is_executable() else "HALTED")
        return issue_coa(
            private_key_raw=self._priv_key,
            public_key_raw=self._pub_key,
            lease_receipt=self.lease.to_receipt(),
            manifest=manifest,
            telemetry_frame=frame,
            axiom_verdict=verdict,
            extra_claims=extra_claims,
        )

    def _forward_upstream(
        self, raw_body: bytes, content_type: str
    ) -> Tuple[int, Dict[str, Any]]:
        assert self.config.upstream_url is not None
        req = urllib.request.Request(
            self.config.upstream_url,
            data=raw_body,
            headers={"Content-Type": content_type or "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return int(resp.status), data
        except urllib.error.HTTPError as err:
            body_bytes = err.read()
            try:
                data = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                data = {"error": str(err)}
            return int(err.code), data

    def _process_mcp_request(
        self, raw_body: bytes, content_type: str, role: str = "full"
    ) -> Tuple[int, Dict[str, Any]]:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return 400, {"error": "Invalid JSON request body"}
        if not isinstance(payload, dict):
            return 400, {"error": "JSON-RPC payload must be an object"}

        rpc_id = payload.get("id")
        method = payload.get("method", "")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

        # Stage 1: Hardware telemetry & monotonic SessionLease check
        ok_tel, tel_reason, frame = self._acquire_and_check_telemetry()
        if not ok_tel:
            self._record_ledger({"action": "HALT_TELEMETRY", "method": method, "reason": tel_reason})
            return 503, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {
                    "code": -32003,
                    "message": f"STIM Stage 1 halt: {tel_reason}",
                    "data": {"lease": self.lease.to_receipt()},
                },
            }

        # Capability allowlist check
        allowed_caps = (
            self.config.read_only_scopes
            if role == "read_only"
            else self.config.capability_scopes
        )
        if method not in allowed_caps:
            self._record_ledger({"action": "DENY_METHOD", "method": method, "role": role})
            return 403, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {"code": -32601, "message": f"Method out of capability scope: {method}"},
            }

        tool_name = params.get("name") if method == "tools/call" else None
        if method == "tools/call":
            if not isinstance(tool_name, str) or tool_name not in allowed_caps:
                self._record_ledger({"action": "DENY_TOOL", "tool": tool_name, "role": role})
                return 403, {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {"code": -32001, "message": f"Tool out of capability scope: {tool_name}"},
                }

        # Namespace / path traversal safety check
        for target in _extract_candidate_paths(params):
            ok_ns, ns_msg = is_safe_namespace_target(target, self.config.allowed_namespaces)
            if not ok_ns:
                self._record_ledger({"action": "DENY_NAMESPACE", "target": target, "reason": ns_msg})
                return 403, {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {"code": -32002, "message": f"Namespace violation: {ns_msg}"},
                }

        # Byte-proportional FLOPs accounting
        declared_flops = 0
        if isinstance(params.get("flops"), (int, float)) and params["flops"] > 0:
            declared_flops = int(params["flops"])
        proportional_flops = max(declared_flops, len(raw_body) * self.config.flops_per_byte)
        ok_flops, flops_msg = self.lease.consume_flops(proportional_flops)
        if not ok_flops:
            self._emit_halt_alert(flops_msg, frame)
            self._record_ledger({"action": "HALT_FLOPS", "cost": proportional_flops, "reason": flops_msg})
            return 429, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {
                    "code": -32004,
                    "message": f"STIM FLOPs budget revoked: {flops_msg}",
                    "data": {"lease": self.lease.to_receipt()},
                },
            }

        # Stage 2: STIMGuard cognitive & thermodynamic axiom check
        guard_context: Dict[str, Any] = {}
        if isinstance(params.get("arguments"), dict):
            args = params["arguments"]
            for k in ("efficiency", "energy_input_j", "work_output_j", "entropy_delta", "claim_source"):
                if k in args:
                    guard_context[k] = args[k]
        sample = frame.get("sample", {}) if frame else {}
        if sample.get("max_temp_c") is not None:
            guard_context["measured_temp_c"] = sample["max_temp_c"]
        if sample.get("total_watts") is not None:
            guard_context["measured_watts"] = sample["total_watts"]

        text_to_check = json.dumps(params, sort_keys=True)
        stim_result = self.guard.check(text_to_check, context=guard_context)
        if stim_result.status in (
            CheckStatus.REJECT,
            CheckStatus.MAIM,
            CheckStatus.AUTHORITY_DISPUTED,
        ):
            self._record_ledger(
                {
                    "action": "DENY_AXIOM",
                    "status": stim_result.status.value,
                    "axioms": stim_result.axioms_violated,
                }
            )
            return 422, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {
                    "code": -32005,
                    "message": f"STIM Stage 2 gate {stim_result.status.value}: {stim_result.deterrence_message}",
                    "data": {"axioms_violated": stim_result.axioms_violated},
                },
            }

        # Forward to loopback upstream if configured, otherwise emit local ACK + CoA
        if self.config.upstream_url is not None:
            status_code, upstream_resp = self._forward_upstream(raw_body, content_type)
            self._record_ledger(
                {
                    "action": "FORWARD_OK",
                    "method": method,
                    "tool": tool_name,
                    "status": status_code,
                    "flops": proportional_flops,
                    "telemetry_seq": frame.get("sequence") if frame else None,
                }
            )
            return status_code, upstream_resp

        coa = self.build_current_coa(
            axiom_verdict=stim_result.status.value,
            extra_claims={"method": method, "tool": tool_name, "flops_charged": proportional_flops},
        )
        self._record_ledger(
            {
                "action": "EXECUTE_OK",
                "method": method,
                "tool": tool_name,
                "flops": proportional_flops,
                "coa_id": coa["id"],
            }
        )
        return 200, {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "status": "EXECUTED",
                "lease": self.lease.to_receipt(),
                "coa": coa,
            },
        }

    def start(self) -> "STIMSimplexProxy":
        proxy = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                # Keep test/CI stdout clean; all events go to hash-chained ledger.
                return

            def _send_json(self, status_code: int, body: Dict[str, Any]) -> None:
                raw = json.dumps(body, sort_keys=True).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                path = urllib.parse.urlparse(self.path).path
                if path == "/health":
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "lease_state": proxy.lease.state,
                            "public_key_multibase": proxy.public_key_multibase,
                        },
                    )
                    return

                if proxy._authenticate(self.headers) is None:
                    proxy._record_ledger({"action": "AUTH_FAIL_GET", "path": path})
                    self._send_json(401, {"error": "Unauthorized"})
                    return

                if path == "/stim/lease":
                    proxy._acquire_and_check_telemetry()
                    self._send_json(200, proxy.lease.to_receipt())
                    return

                if path == "/stim/coa":
                    proxy._acquire_and_check_telemetry()
                    self._send_json(200, proxy.build_current_coa())
                    return

                self._send_json(404, {"error": f"Unknown endpoint: {path}"})

            def do_POST(self) -> None:
                path = urllib.parse.urlparse(self.path).path
                if path not in ("/mcp", "/"):
                    self._send_json(404, {"error": f"Unknown endpoint: {path}"})
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"error": "Invalid Content-Length header"})
                    return

                if length <= 0 or length > proxy.config.max_request_bytes:
                    self._send_json(413, {"error": "Payload empty or exceeds max_request_bytes"})
                    return

                role = proxy._authenticate(self.headers)
                if role is None:
                    proxy._record_ledger({"action": "AUTH_FAIL_POST", "path": path})
                    self._send_json(401, {"error": "Unauthorized"})
                    return

                raw_body = self.rfile.read(length)
                status_code, resp = proxy._process_mcp_request(
                    raw_body, self.headers.get("Content-Type", "application/json"), role=role
                )
                self._send_json(status_code, resp)

        ThreadingHTTPServer.allow_reuse_address = True
        self._httpd = ThreadingHTTPServer(
            (self.config.listen_host, self.config.listen_port), _Handler
        )
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="stim-simplex-proxy", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> "STIMSimplexProxy":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

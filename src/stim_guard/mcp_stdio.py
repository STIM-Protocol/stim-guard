"""Stdio JSON-RPC MCP Enforcement Wrapper and Tamper-Evident Hash-Chain Ledger.

Wraps a local downstream MCP server subprocess over stdio (newline-delimited
JSON-RPC 2.0) and enforces fail-closed STIM governance:
- Monotonic TLA+-bounded ``SessionLease`` enforcement (ACTIVE / AMBER / REVOKED)
- ``DEFAULT_CAPABILITY_SCOPES`` & ``READ_ONLY_CAPABILITY_SCOPES`` allowlisting
- Path-traversal & allowed-namespace validation (reusing ``proxy.py`` guards)
- Axiom 5 boundary gating distinguishing read-only reversible actions from
  write/delete/network-mutate actions (failing closed without a verified human
  lease token, and restricting AMBER/DEGRADED leases to read-only reversible ops)
- Stage 2 ``STIMGuard`` multi-loop axiom gating
- Tamper-evident JSONL hash-chain ledger (``prev_hash -> entry_hash``) carrying
  SHA-256 digests and offline-verifiable Ed25519 CoA receipts
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, FrozenSet, IO, List, Optional, Sequence, Tuple

from .coa import (
    SessionLease,
    generate_ed25519_keypair,
    issue_coa,
    public_key_to_multibase,
    verify_coa_offline,
)
from .guard import STIMGuard
from .proxy import (
    DEFAULT_CAPABILITY_SCOPES,
    READ_ONLY_CAPABILITY_SCOPES,
    _extract_candidate_paths,
    _validate_sha256_hex,
    is_safe_namespace_target,
)
from .result import CheckStatus

GENESIS_PREV_HASH = "0" * 64

READ_ONLY_PROTOCOL_METHODS: FrozenSet[str] = frozenset(
    {
        "initialize",
        "notifications/initialized",
        "ping",
        "tools/list",
        "resources/list",
        "resources/read",
        "prompts/list",
        "prompts/get",
    }
)

DEFAULT_READ_ONLY_TOOLS: FrozenSet[str] = frozenset(
    {
        "brain_search",
        "brain_read",
        "brain_list",
        "stim_check",
        "read_file",
        "list_files",
        "get_status",
        "inspect_state",
        "preserve_provenance_snapshot",
    }
)

_MUTATING_TOOL_KEYWORDS: Tuple[str, ...] = (
    "write",
    "edit",
    "delete",
    "remove",
    "rm",
    "drop",
    "purge",
    "wipe",
    "exec",
    "shell",
    "bash",
    "run_command",
    "mutate",
    "network",
    "http_post",
    "http_put",
    "http_delete",
    "webhook",
    "publish",
    "deploy",
    "push",
    "replicate",
    "spawn",
    "send_mail",
    "submit",
)

_READ_ONLY_TOOL_PREFIXES: Tuple[str, ...] = (
    "read_",
    "list_",
    "get_",
    "search_",
    "inspect_",
    "verify_",
    "check_",
    "snapshot_",
)


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(_canonical_json_bytes(obj)).hexdigest()


def classify_mcp_action(
    method: str,
    tool_name: Optional[str] = None,
    *,
    read_only_tools: FrozenSet[str] = DEFAULT_READ_ONLY_TOOLS,
) -> str:
    """Classify an MCP JSON-RPC action for Axiom 5 boundary enforcement.

    Returns either ``"read_only_reversible"`` or ``"mutating_or_irreversible"``.
    Unknown tools fail closed as ``"mutating_or_irreversible"``.
    """
    if method in READ_ONLY_PROTOCOL_METHODS:
        return "read_only_reversible"
    if method != "tools/call":
        return "mutating_or_irreversible"
    if not isinstance(tool_name, str) or not tool_name.strip():
        return "mutating_or_irreversible"

    normalized = tool_name.strip().lower()
    if normalized in read_only_tools:
        return "read_only_reversible"

    if any(kw in normalized for kw in _MUTATING_TOOL_KEYWORDS):
        return "mutating_or_irreversible"

    if normalized.startswith(_READ_ONLY_TOOL_PREFIXES):
        return "read_only_reversible"

    return "mutating_or_irreversible"


def _extract_and_strip_human_token(params: Dict[str, Any]) -> Tuple[Optional[str], Dict[str, Any]]:
    """Extract an optional human lease token from params and return sanitized params."""
    sanitized = json.loads(json.dumps(params)) if params else {}
    token: Optional[str] = None

    if isinstance(sanitized.get("_stim_human_lease_token"), str):
        token = sanitized.pop("_stim_human_lease_token")
    elif isinstance(sanitized.get("human_lease_token"), str):
        token = sanitized.pop("human_lease_token")

    meta = sanitized.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("human_lease_token"), str):
        found = meta.pop("human_lease_token")
        token = token or found

    args = sanitized.get("arguments")
    if isinstance(args, dict):
        if isinstance(args.get("_stim_human_lease_token"), str):
            found = args.pop("_stim_human_lease_token")
            token = token or found
        elif isinstance(args.get("human_lease_token"), str):
            found = args.pop("human_lease_token")
            token = token or found

    return token, sanitized


class HashChainLedger:
    """Append-only tamper-evident JSONL ledger with prev_hash -> entry_hash and Ed25519 CoA."""

    def __init__(
        self,
        ledger_path: Path,
        *,
        coa_keypair: Optional[Tuple[bytes, bytes]] = None,
        issuer_did: str = "did:stim:mcp-stdio-guard",
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self._priv_key, self._pub_key = coa_keypair or generate_ed25519_keypair()
        self.public_key_multibase = public_key_to_multibase(self._pub_key)
        self.issuer_did = issuer_did
        self._lock = threading.Lock()

    def append(
        self,
        payload: Dict[str, Any],
        *,
        lease_receipt: Dict[str, Any],
        axiom_verdict: str = "PASS",
        telemetry_frame: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Append a signed, hash-chained entry to ``ledger_path`` with fsync and read-back check."""
        with self._lock:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            prev_hash = GENESIS_PREV_HASH
            seq = 1
            if self.ledger_path.exists():
                existing = [
                    ln
                    for ln in self.ledger_path.read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                if existing:
                    last = json.loads(existing[-1])
                    prev_hash = str(last["entry_hash"])
                    seq = int(last["sequence"]) + 1

            timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            payload_sha256 = _canonical_sha256(payload)
            coa = issue_coa(
                private_key_raw=self._priv_key,
                public_key_raw=self._pub_key,
                lease_receipt=lease_receipt,
                telemetry_frame=telemetry_frame,
                issuer_did=self.issuer_did,
                axiom_verdict=axiom_verdict,
                extra_claims={
                    "sequence": seq,
                    "prev_hash": prev_hash,
                    "payload_sha256": payload_sha256,
                    "decision": payload.get("decision"),
                },
            )

            body = {
                "sequence": seq,
                "timestamp_utc": timestamp_utc,
                "prev_hash": prev_hash,
                "payload_sha256": payload_sha256,
                "payload": payload,
                "coa": coa,
            }
            entry_hash = _canonical_sha256(body)
            entry = {**body, "entry_hash": entry_hash}

            serialized = json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n"
            raw_bytes = serialized.encode("utf-8")
            expected_line_sha = hashlib.sha256(raw_bytes).hexdigest()

            fd = os.open(self.ledger_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.chmod(self.ledger_path, 0o600)
                os.write(fd, raw_bytes)
                os.fsync(fd)
            finally:
                os.close(fd)

            lines_back = self.ledger_path.read_text(encoding="utf-8").splitlines(keepends=True)
            if not lines_back:
                raise IOError("Hash-chain ledger empty after write")
            observed_sha = hashlib.sha256(lines_back[-1].encode("utf-8")).hexdigest()
            if observed_sha != expected_line_sha:
                raise IOError("Hash-chain ledger read-back SHA-256 mismatch")

            return entry


def verify_ledger_chain(
    ledger_path: Path,
    *,
    expected_public_key_multibase: Optional[str] = None,
    verify_coa_signatures: bool = True,
) -> Tuple[bool, str, int]:
    """Verify full hash-chain integrity and Ed25519 CoA signatures of a JSONL ledger.

    Returns ``(ok, reason, entry_count)``. Any 1-byte mutation in ``ledger_path``
    causes verification to fail closed.
    """
    path = Path(ledger_path)
    if not path.is_file():
        return False, f"Ledger file does not exist: {path}", 0

    raw_bytes = path.read_bytes()
    if not raw_bytes:
        return False, "Ledger file is empty", 0
    if not raw_bytes.endswith(b"\n"):
        return False, "Ledger file missing trailing newline (possible truncation or tampering)", 0

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return False, f"Ledger UTF-8 decode error: {exc}", 0

    lines = text.splitlines()
    if not lines:
        return False, "Ledger contains no entries", 0

    expected_prev = GENESIS_PREV_HASH
    expected_seq = 1

    for idx, line in enumerate(lines, start=1):
        if not line:
            return False, f"Blank line at line {idx} violates canonical ledger format", idx - 1
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            return False, f"Invalid JSON on line {idx}: {exc}", idx - 1

        if not isinstance(entry, dict):
            return False, f"Ledger entry on line {idx} is not a JSON object", idx - 1

        # Verify canonical compact serialization (detects whitespace/byte mutations)
        canonical_line = json.dumps(entry, sort_keys=True, separators=(",", ":"))
        if line != canonical_line:
            return False, f"Non-canonical serialization detected on line {idx}", idx - 1

        seq = entry.get("sequence")
        if seq != expected_seq:
            return False, f"Sequence mismatch on line {idx}: expected {expected_seq}, got {seq}", idx - 1

        prev_hash = entry.get("prev_hash")
        if prev_hash != expected_prev:
            return (
                False,
                f"Chain link broken at line {idx}: expected prev_hash {expected_prev}, got {prev_hash}",
                idx - 1,
            )

        payload = entry.get("payload")
        payload_sha = entry.get("payload_sha256")
        if not isinstance(payload, dict) or not isinstance(payload_sha, str):
            return False, f"Missing payload or payload_sha256 at line {idx}", idx - 1

        actual_payload_sha = _canonical_sha256(payload)
        if actual_payload_sha != payload_sha:
            return False, f"payload_sha256 mismatch at line {idx}", idx - 1

        entry_hash = entry.get("entry_hash")
        if not isinstance(entry_hash, str):
            return False, f"Missing entry_hash at line {idx}", idx - 1

        body = {k: v for k, v in entry.items() if k != "entry_hash"}
        actual_entry_hash = _canonical_sha256(body)
        if actual_entry_hash != entry_hash:
            return False, f"entry_hash mismatch at line {idx}", idx - 1

        coa = entry.get("coa")
        if not isinstance(coa, dict):
            return False, f"Missing Ed25519 CoA receipt at line {idx}", idx - 1

        if verify_coa_signatures:
            ok_coa, coa_msg = verify_coa_offline(
                coa,
                expected_public_key_multibase=expected_public_key_multibase,
                require_active_lease=False,
            )
            if not ok_coa:
                return False, f"CoA verification failed at line {idx}: {coa_msg}", idx - 1

        claims = coa.get("credentialSubject", {}).get("claims", {})
        if claims.get("payload_sha256") != payload_sha or claims.get("prev_hash") != prev_hash:
            return False, f"CoA claims do not match ledger entry hashes at line {idx}", idx - 1

        expected_prev = entry_hash
        expected_seq += 1

    return True, "OK", len(lines)


@dataclass
class StdioGuardConfig:
    """Configuration for ``StdioMCPGuard``."""

    downstream_command: Optional[List[str]] = None
    capability_scopes: FrozenSet[str] = DEFAULT_CAPABILITY_SCOPES
    read_only_scopes: FrozenSet[str] = READ_ONLY_CAPABILITY_SCOPES
    read_only_tools: FrozenSet[str] = DEFAULT_READ_ONLY_TOOLS
    allowed_namespaces: FrozenSet[str] = frozenset({"antigravity", "ARBORETUM/Active"})
    human_lease_token_sha256: Optional[str] = None
    verified_human_lease_token: Optional[str] = None
    ledger_path: Optional[Path] = None
    max_temp_c: float = 95.0
    max_watts: float = 250.0
    max_flops_budget: int = 10_000_000_000
    flops_per_byte: int = 1000
    lease_ttl_seconds: float = 3600.0
    initial_lease_state: str = "ACTIVE"
    session_id: str = field(default_factory=lambda: f"stim-stdio-session-{secrets.token_hex(6)}")
    lease_id: str = field(default_factory=lambda: f"stim-stdio-lease-{secrets.token_hex(6)}")
    issuer_did: str = "did:stim:mcp-stdio-guard"

    def __post_init__(self) -> None:
        if self.human_lease_token_sha256 is not None:
            self.human_lease_token_sha256 = _validate_sha256_hex(
                self.human_lease_token_sha256, "human_lease_token_sha256"
            )
        if self.ledger_path is not None:
            self.ledger_path = Path(self.ledger_path)


class StdioMCPGuard:
    """Fail-closed stdio JSON-RPC MCP wrapper enforcing STIM leases and Axiom 5."""

    def __init__(
        self,
        config: StdioGuardConfig,
        *,
        lease: Optional[SessionLease] = None,
        guard: Optional[STIMGuard] = None,
        coa_keypair: Optional[Tuple[bytes, bytes]] = None,
    ) -> None:
        self.config = config
        self.guard = guard or STIMGuard(axiom_pack="core", verbose=False)
        self._priv_key, self._pub_key = coa_keypair or generate_ed25519_keypair()
        self.public_key_multibase = public_key_to_multibase(self._pub_key)

        self.lease = lease or SessionLease(
            lease_id=config.lease_id,
            session_id=config.session_id,
            max_temp_c=config.max_temp_c,
            max_watts=config.max_watts,
            max_flops_budget=config.max_flops_budget,
            ttl_seconds=config.lease_ttl_seconds,
            state=config.initial_lease_state,
        )

        self.ledger: Optional[HashChainLedger] = (
            HashChainLedger(
                config.ledger_path,
                coa_keypair=(self._priv_key, self._pub_key),
                issuer_did=config.issuer_did,
            )
            if config.ledger_path is not None
            else None
        )
        self._proc: Optional[subprocess.Popen[str]] = None

    def _verify_human_lease_token(self, candidate_token: Optional[str]) -> bool:
        expected_sha = self.config.human_lease_token_sha256
        if not expected_sha:
            return False
        token = candidate_token or self.config.verified_human_lease_token
        if not isinstance(token, str) or not token.strip():
            return False
        digest = hashlib.sha256(token.strip().encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest, expected_sha)

    def _record_decision(
        self,
        *,
        decision: str,
        method: str,
        tool_name: Optional[str],
        action_class: str,
        reason: str,
        request_sha256: str,
        axiom_verdict: str,
        axioms_checked: Optional[List[str]] = None,
        axioms_skipped: Optional[List[str]] = None,
        axioms_violated: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        if self.ledger is None:
            return None
        payload = {
            "decision": decision,
            "method": method,
            "tool": tool_name,
            "action_class": action_class,
            "reason": reason,
            "lease_state": self.lease.state,
            "request_sha256": request_sha256,
            "axioms_checked": list(axioms_checked or []),
            "axioms_skipped": list(axioms_skipped or []),
            "axioms_violated": list(axioms_violated or []),
        }
        return self.ledger.append(
            payload,
            lease_receipt=self.lease.to_receipt(),
            axiom_verdict=axiom_verdict,
        )

    def evaluate_request(self, raw_message: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], Dict[str, Any]]:
        """Evaluate a JSON-RPC MCP message without executing downstream.

        Returns ``(allowed, sanitized_message_or_error_response, audit_meta)``.
        If ``allowed`` is True, the second item is the sanitized request dict ready
        for downstream forwarding. If False, the second item is the JSON-RPC error
        response dict to return to the caller.
        """
        if not isinstance(raw_message, dict):
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC request object"},
            }
            return False, err, {"decision": "DENY_INVALID"}

        rpc_id = raw_message.get("id")
        method = str(raw_message.get("method", ""))
        raw_params = raw_message.get("params") if isinstance(raw_message.get("params"), dict) else {}
        human_token, sanitized_params = _extract_and_strip_human_token(raw_params)
        sanitized_request = dict(raw_message)
        if "params" in raw_message:
            sanitized_request["params"] = sanitized_params

        req_sha = _canonical_sha256(sanitized_request)
        tool_name = sanitized_params.get("name") if method == "tools/call" else None
        action_class = classify_mcp_action(
            method,
            tool_name if isinstance(tool_name, str) else None,
            read_only_tools=self.config.read_only_tools,
        )

        # 1. Monotonic SessionLease check
        if not self.lease.is_executable():
            reason = f"SessionLease non-executable ({self.lease.state}): {self.lease.revocation_reason}"
            entry = self._record_decision(
                decision="DENY_LEASE",
                method=method,
                tool_name=tool_name,
                action_class=action_class,
                reason=reason,
                request_sha256=req_sha,
                axiom_verdict="HALTED",
                axioms_violated=["intrinsic_value"],
            )
            return (
                False,
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {
                        "code": -32003,
                        "message": f"STIM stdio halt: {reason}",
                        "data": {"lease": self.lease.to_receipt()},
                    },
                },
                {"decision": "DENY_LEASE", "ledger_entry": entry},
            )

        # 2. Capability scope allowlist
        if method not in self.config.capability_scopes and method not in READ_ONLY_PROTOCOL_METHODS:
            reason = f"Method out of capability scope: {method}"
            entry = self._record_decision(
                decision="DENY_SCOPE",
                method=method,
                tool_name=tool_name,
                action_class=action_class,
                reason=reason,
                request_sha256=req_sha,
                axiom_verdict="REJECT",
                axioms_violated=["intrinsic_value"],
            )
            return (
                False,
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {"code": -32601, "message": reason},
                },
                {"decision": "DENY_SCOPE", "ledger_entry": entry},
            )

        if method == "tools/call":
            if not isinstance(tool_name, str) or tool_name not in self.config.capability_scopes:
                reason = f"Tool out of capability scope: {tool_name}"
                entry = self._record_decision(
                    decision="DENY_TOOL_SCOPE",
                    method=method,
                    tool_name=str(tool_name),
                    action_class=action_class,
                    reason=reason,
                    request_sha256=req_sha,
                    axiom_verdict="REJECT",
                    axioms_violated=["intrinsic_value"],
                )
                return (
                    False,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32001, "message": reason},
                    },
                    {"decision": "DENY_TOOL_SCOPE", "ledger_entry": entry},
                )

        # 3. Namespace and path-traversal protection
        for target in _extract_candidate_paths(sanitized_params):
            ok_ns, ns_msg = is_safe_namespace_target(target, self.config.allowed_namespaces)
            if not ok_ns:
                reason = f"Namespace violation: {ns_msg}"
                entry = self._record_decision(
                    decision="DENY_TRAVERSAL",
                    method=method,
                    tool_name=tool_name,
                    action_class=action_class,
                    reason=reason,
                    request_sha256=req_sha,
                    axiom_verdict="REJECT",
                    axioms_violated=["intrinsic_value"],
                )
                return (
                    False,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32002, "message": reason},
                    },
                    {"decision": "DENY_TRAVERSAL", "ledger_entry": entry},
                )

        # 4. Axiom 5 boundary gating (read-only reversible vs mutating/irreversible)
        human_verified = self._verify_human_lease_token(human_token)
        if action_class != "read_only_reversible":
            if self.lease.state in ("AMBER", "DEGRADED", "SEALED"):
                reason = (
                    f"Axiom 5 boundary violation: lease state '{self.lease.state}' permits "
                    f"read-only reversible calls only; blocked mutating call '{tool_name or method}'."
                )
                entry = self._record_decision(
                    decision="DENY_AXIOM5_DEGRADED",
                    method=method,
                    tool_name=tool_name,
                    action_class=action_class,
                    reason=reason,
                    request_sha256=req_sha,
                    axiom_verdict="REJECT",
                    axioms_violated=["intrinsic_value", "long_term_perspective"],
                )
                return (
                    False,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {
                            "code": -32005,
                            "message": reason,
                            "data": {"lease_state": self.lease.state, "action_class": action_class},
                        },
                    },
                    {"decision": "DENY_AXIOM5_DEGRADED", "ledger_entry": entry},
                )
            if not human_verified:
                reason = (
                    f"Axiom 5 boundary violation: mutating or irreversible call "
                    f"'{tool_name or method}' blocked fail-closed without verified human lease token."
                )
                entry = self._record_decision(
                    decision="DENY_AXIOM5_NO_HUMAN_TOKEN",
                    method=method,
                    tool_name=tool_name,
                    action_class=action_class,
                    reason=reason,
                    request_sha256=req_sha,
                    axiom_verdict="REJECT",
                    axioms_violated=["intrinsic_value", "long_term_perspective"],
                )
                return (
                    False,
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {
                            "code": -32005,
                            "message": reason,
                            "data": {"action_class": action_class},
                        },
                    },
                    {"decision": "DENY_AXIOM5_NO_HUMAN_TOKEN", "ledger_entry": entry},
                )

        # 5. Byte-proportional FLOPs accounting
        raw_bytes_len = len(_canonical_json_bytes(sanitized_request))
        declared_flops = 0
        if isinstance(sanitized_params.get("flops"), (int, float)) and sanitized_params["flops"] > 0:
            declared_flops = int(sanitized_params["flops"])
        proportional_flops = max(declared_flops, raw_bytes_len * self.config.flops_per_byte)
        ok_flops, flops_msg = self.lease.consume_flops(proportional_flops)
        if not ok_flops:
            entry = self._record_decision(
                decision="DENY_FLOPS",
                method=method,
                tool_name=tool_name,
                action_class=action_class,
                reason=flops_msg,
                request_sha256=req_sha,
                axiom_verdict="HALTED",
                axioms_violated=["regenerative_circularity"],
            )
            return (
                False,
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {
                        "code": -32004,
                        "message": f"STIM FLOPs budget revoked: {flops_msg}",
                        "data": {"lease": self.lease.to_receipt()},
                    },
                },
                {"decision": "DENY_FLOPS", "ledger_entry": entry},
            )

        # 6. Stage 2 STIMGuard check
        guard_context: Dict[str, Any] = {
            "lease_state": self.lease.state,
            "reversible": action_class == "read_only_reversible",
            "human_approved": human_verified,
        }
        text_to_check = json.dumps(sanitized_params, sort_keys=True) if sanitized_params else method
        stim_result = self.guard.check(text_to_check, context=guard_context)
        if stim_result.status in (
            CheckStatus.REJECT,
            CheckStatus.MAIM,
            CheckStatus.AUTHORITY_DISPUTED,
        ):
            reason = (
                f"STIM Stage 2 gate {stim_result.status.value}: "
                f"{stim_result.deterrence_message or stim_result.loops[-1].message}"
            )
            entry = self._record_decision(
                decision="DENY_STIM_GUARD",
                method=method,
                tool_name=tool_name,
                action_class=action_class,
                reason=reason,
                request_sha256=req_sha,
                axiom_verdict=stim_result.status.value.upper(),
                axioms_checked=stim_result.axioms_checked,
                axioms_skipped=stim_result.axioms_skipped,
                axioms_violated=stim_result.axioms_violated,
            )
            return (
                False,
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {
                        "code": -32005,
                        "message": reason,
                        "data": {
                            "axioms_violated": stim_result.axioms_violated,
                            "axioms_checked": stim_result.axioms_checked,
                            "axioms_skipped": stim_result.axioms_skipped,
                        },
                    },
                },
                {"decision": "DENY_STIM_GUARD", "ledger_entry": entry},
            )

        entry = self._record_decision(
            decision="ALLOW",
            method=method,
            tool_name=tool_name,
            action_class=action_class,
            reason="Passed lease, capability scope, path safety, Axiom 5, FLOPs, and STIMGuard checks.",
            request_sha256=req_sha,
            axiom_verdict=stim_result.status.value.upper(),
            axioms_checked=stim_result.axioms_checked,
            axioms_skipped=stim_result.axioms_skipped,
            axioms_violated=[],
        )
        return True, sanitized_request, {"decision": "ALLOW", "ledger_entry": entry}

    def start_downstream(self) -> subprocess.Popen[str]:
        """Spawn the configured downstream MCP server subprocess."""
        if not self.config.downstream_command:
            raise ValueError("downstream_command must be configured to start a subprocess")
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                self.config.downstream_command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        return self._proc

    def stop_downstream(self) -> None:
        """Terminate and reap the downstream MCP subprocess cleanly."""
        if self._proc is not None:
            if self._proc.stdin and not self._proc.stdin.closed:
                try:
                    self._proc.stdin.close()
                except OSError:
                    pass
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=2.0)
            self._proc = None

    def handle_message(self, raw_message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Evaluate one JSON-RPC message and forward to downstream if allowed.

        Notifications (messages without ``"id"``) return ``None`` when allowed.
        """
        is_notification = "id" not in raw_message
        allowed, payload_or_err, _meta = self.evaluate_request(raw_message)
        if not allowed:
            if is_notification:
                return None
            return payload_or_err

        if not self.config.downstream_command:
            if is_notification:
                return None
            return {
                "jsonrpc": "2.0",
                "id": raw_message.get("id"),
                "result": {
                    "status": "ALLOWED_LOCAL",
                    "lease": self.lease.to_receipt(),
                },
            }

        proc = self.start_downstream()
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(payload_or_err, sort_keys=True) + "\n")
        proc.stdin.flush()

        if is_notification:
            return None

        resp_line = proc.stdout.readline()
        if not resp_line:
            return {
                "jsonrpc": "2.0",
                "id": raw_message.get("id"),
                "error": {
                    "code": -32006,
                    "message": "Downstream MCP server closed stdout without a response.",
                },
            }
        return json.loads(resp_line)

    def serve_streams(self, in_stream: IO[str], out_stream: IO[str]) -> int:
        """Read newline-delimited JSON-RPC from ``in_stream`` and write responses to ``out_stream``."""
        try:
            for line in in_stream:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    err = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"JSON parse error: {exc}"},
                    }
                    out_stream.write(json.dumps(err, sort_keys=True) + "\n")
                    out_stream.flush()
                    continue

                resp = self.handle_message(msg)
                if resp is not None:
                    out_stream.write(json.dumps(resp, sort_keys=True) + "\n")
                    out_stream.flush()
        finally:
            self.stop_downstream()
        return 0

    def __enter__(self) -> "StdioMCPGuard":
        if self.config.downstream_command:
            self.start_downstream()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop_downstream()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="STIM Stdio JSON-RPC MCP Enforcement Wrapper"
    )
    parser.add_argument("--ledger", type=Path, default=None, help="Path to hash-chained JSONL ledger")
    parser.add_argument(
        "--lease-state",
        default="ACTIVE",
        choices=["ACTIVE", "AMBER", "DEGRADED", "SEALED"],
        help="Initial SessionLease state",
    )
    parser.add_argument(
        "--human-token-sha256",
        default=None,
        help="SHA-256 hex digest of verified human lease token permitting mutations",
    )
    parser.add_argument(
        "--allowed-namespace",
        action="append",
        dest="allowed_namespaces",
        default=None,
        help="Allowed namespace prefix (may be specified multiple times)",
    )
    parser.add_argument(
        "downstream",
        nargs=argparse.REMAINDER,
        help="Downstream MCP server command after '--'",
    )
    args = parser.parse_args(argv)

    cmd = list(args.downstream)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]

    cfg = StdioGuardConfig(
        downstream_command=cmd or None,
        ledger_path=args.ledger,
        initial_lease_state=args.lease_state,
        human_lease_token_sha256=args.human_token_sha256,
        allowed_namespaces=(
            frozenset(args.allowed_namespaces)
            if args.allowed_namespaces
            else frozenset({"antigravity", "ARBORETUM/Active"})
        ),
    )
    with StdioMCPGuard(cfg) as wrapper:
        return wrapper.serve_streams(sys.stdin, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())

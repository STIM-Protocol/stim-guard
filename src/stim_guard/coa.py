"""TLA+-bounded SessionLease state machine and Ed25519 CoA signing engine.

Implements:
- Bitcoin-alphabet Base58btc encoding/decoding for W3C DataIntegrity/Ed25519
  multibase signatures (``z...``)
- Deterministic Merkle root calculation over deliverable SHA-256 digests
- Canonical JSON manifest hashing compatible with ``leo-gate``
- Monotonic ``SessionLease`` bounded by ``STIM_Session_Lease_v1.tla`` invariants
- Offline Ed25519 Certificate of Attribution (CoA) issuance and verification
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_MAP = {ch: idx for idx, ch in enumerate(_B58_ALPHABET)}

TERMINAL_LEASE_STATES = frozenset({"REVOKED", "EXPIRED", "SUSPENDED"})
VALID_LEASE_STATES = frozenset({"ACTIVE", "DEGRADED", "AMBER", "SEALED", "REVOKED", "EXPIRED", "SUSPENDED"})


def b58encode(data: bytes) -> str:
    """Encode raw bytes using Bitcoin Base58 alphabet."""
    if not data:
        return ""
    num = int.from_bytes(data, "big")
    chars: List[str] = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(_B58_ALPHABET[rem])
    leading_zeros = 0
    for byte in data:
        if byte == 0:
            leading_zeros += 1
        else:
            break
    return ("1" * leading_zeros) + "".join(reversed(chars))


def b58decode(encoded: str) -> bytes:
    """Decode a Bitcoin Base58 string back to raw bytes."""
    if not encoded:
        return b""
    num = 0
    for ch in encoded:
        if ch not in _B58_MAP:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        num = num * 58 + _B58_MAP[ch]
    leading_zeros = 0
    for ch in encoded:
        if ch == "1":
            leading_zeros += 1
        else:
            break
    decoded = num.to_bytes((num.bit_length() + 7) // 8, "big") if num > 0 else b""
    return (b"\x00" * leading_zeros) + decoded


def generate_ed25519_keypair() -> Tuple[bytes, bytes]:
    """Generate an ephemeral Ed25519 keypair returning ``(private_raw, public_raw)``."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return priv_raw, pub_raw


def public_key_to_multibase(public_key_raw: bytes) -> str:
    """Encode a 32-byte raw Ed25519 public key into a ``z...`` multibase string."""
    if len(public_key_raw) != 32:
        raise ValueError(f"Expected 32-byte Ed25519 public key, got {len(public_key_raw)} bytes")
    return "z" + b58encode(public_key_raw)


def multibase_to_public_key(multibase: str) -> bytes:
    """Decode a ``z...`` multibase Ed25519 public key string into 32 raw bytes."""
    if not isinstance(multibase, str) or not multibase.startswith("z") or len(multibase) < 2:
        raise ValueError("Ed25519 multibase key must start with 'z'")
    raw = b58decode(multibase[1:])
    if len(raw) != 32:
        raise ValueError(f"Decoded Ed25519 public key must be 32 bytes, got {len(raw)}")
    return raw


def canonical_manifest_sha256(manifest: Dict[str, Any]) -> str:
    """Return canonical SHA-256 hex digest of a LEO handoff manifest object."""
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def compute_merkle_root(digests: Sequence[str]) -> str:
    """Compute pairwise SHA-256 Merkle root over an ordered sequence of hex digests."""
    if not digests:
        return hashlib.sha256(b"").hexdigest()
    level = [str(d).lower() for d in digests]
    while len(level) > 1:
        next_level: List[str] = []
        for idx in range(0, len(level), 2):
            left = level[idx]
            right = level[idx + 1] if (idx + 1) < len(level) else left
            combined = hashlib.sha256(f"{left}:{right}".encode("ascii")).hexdigest()
            next_level.append(combined)
        level = next_level
    return level[0]


def _canonical_unsigned_bytes(doc: Dict[str, Any]) -> bytes:
    unsigned = {k: v for k, v in doc.items() if k != "proof"}
    return json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass
class SessionLease:
    """Monotonic TLA+-aligned execution lease bounded by thermal, TDP, and FLOPs caps."""

    lease_id: str
    session_id: str
    max_temp_c: float = 95.0
    max_watts: float = 250.0
    max_flops_budget: int = 10_000_000_000
    ttl_seconds: float = 3600.0
    degraded_ratio: float = 0.90
    tla_spec: str = "STIM_Session_Lease_v1.tla"
    state: str = "ACTIVE"
    flops_consumed: int = 0
    last_telemetry_seq: int = 0
    monotonic_counter: int = 1
    revocation_reason: Optional[str] = None
    issued_at_mono: float = field(default_factory=time.monotonic)
    issued_at_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    expires_at_mono: Optional[float] = None
    expires_at_utc: Optional[str] = None
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.state not in VALID_LEASE_STATES:
            raise ValueError(f"Invalid lease state: {self.state}")
        if self.expires_at_mono is None:
            self.expires_at_mono = self.issued_at_mono + float(self.ttl_seconds)
        if self.expires_at_utc is None:
            issued_dt = datetime.strptime(self.issued_at_utc, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
            self.expires_at_utc = (issued_dt + timedelta(seconds=float(self.ttl_seconds))).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )

    def is_executable(self, now_mono: Optional[float] = None) -> bool:
        """Return True iff lease has not expired or been revoked."""
        with self._lock:
            self._check_expiry_locked(now_mono)
            return self.state in ("ACTIVE", "AMBER", "DEGRADED", "SEALED")

    def _check_expiry_locked(self, now_mono: Optional[float] = None) -> None:
        if self.state in TERMINAL_LEASE_STATES:
            return
        now = time.monotonic() if now_mono is None else float(now_mono)
        assert self.expires_at_mono is not None
        if now >= self.expires_at_mono:
            self.state = "EXPIRED"
            self.revocation_reason = self.revocation_reason or "LEASE_TTL_EXPIRED"
            self.monotonic_counter += 1

    def evaluate_telemetry(
        self,
        sample: Dict[str, Any],
        sequence: int = 0,
        now_mono: Optional[float] = None,
    ) -> str:
        """Update lease state monotonically against a verified hardware telemetry sample."""
        with self._lock:
            if sequence > self.last_telemetry_seq:
                self.last_telemetry_seq = int(sequence)
            self._check_expiry_locked(now_mono)
            if self.state in TERMINAL_LEASE_STATES:
                return self.state

            temp_c = sample.get("max_temp_c")
            total_watts = sample.get("total_watts")

            if temp_c is not None and float(temp_c) > self.max_temp_c:
                self.state = "REVOKED"
                self.revocation_reason = (
                    f"THERMAL_CEILING_EXCEEDED: {float(temp_c):.2f}C > {self.max_temp_c:.2f}C"
                )
                self.monotonic_counter += 1
                return self.state

            if total_watts is not None and float(total_watts) > self.max_watts:
                self.state = "REVOKED"
                self.revocation_reason = (
                    f"POWER_TDP_CEILING_EXCEEDED: {float(total_watts):.2f}W > {self.max_watts:.2f}W"
                )
                self.monotonic_counter += 1
                return self.state

            near_temp = temp_c is not None and float(temp_c) >= (self.max_temp_c * self.degraded_ratio)
            near_watts = total_watts is not None and float(total_watts) >= (
                self.max_watts * self.degraded_ratio
            )
            if near_temp or near_watts:
                if self.state == "ACTIVE":
                    self.state = "AMBER"
                    self.monotonic_counter += 1
            elif self.state in ("AMBER", "DEGRADED"):
                self.state = "ACTIVE"
                self.monotonic_counter += 1

            return self.state

    def consume_flops(self, cost: int, now_mono: Optional[float] = None) -> Tuple[bool, str]:
        """Charge FLOPs against the lease budget; trip monotonically to REVOKED on overflow."""
        with self._lock:
            self._check_expiry_locked(now_mono)
            if self.state in TERMINAL_LEASE_STATES:
                return False, f"Lease terminal ({self.state}): {self.revocation_reason}"
            if int(cost) < 0:
                return False, "FLOP cost cannot be negative"
            if (self.flops_consumed + int(cost)) > self.max_flops_budget:
                self.state = "REVOKED"
                self.revocation_reason = (
                    f"FLOPS_BUDGET_EXCEEDED: {self.flops_consumed + int(cost)} > {self.max_flops_budget}"
                )
                self.monotonic_counter += 1
                return False, self.revocation_reason
            self.flops_consumed += int(cost)
            self.monotonic_counter += 1
            return True, "OK"

    def revoke(self, reason: str) -> None:
        """Manually and monotonically revoke the lease."""
        with self._lock:
            if self.state != "REVOKED":
                self.state = "REVOKED"
                self.revocation_reason = reason
                self.monotonic_counter += 1

    def to_receipt(self) -> Dict[str, Any]:
        """Return a JSON-serializable lease receipt compatible with LEO-Spec gates."""
        with self._lock:
            return {
                "schema": "STIM_Session_Lease_Receipt_v1",
                "tla_spec": self.tla_spec,
                "lease_id": self.lease_id,
                "session_id": self.session_id,
                "state": self.state,
                "issued_at": self.issued_at_utc,
                "expires_at": self.expires_at_utc,
                "max_temp_c": self.max_temp_c,
                "max_watts": self.max_watts,
                "max_flops_budget": self.max_flops_budget,
                "flops_consumed": self.flops_consumed,
                "last_telemetry_seq": self.last_telemetry_seq,
                "monotonic_counter": self.monotonic_counter,
                "revocation_reason": self.revocation_reason,
            }


def issue_coa(
    *,
    private_key_raw: bytes,
    public_key_raw: bytes,
    lease_receipt: Dict[str, Any],
    manifest: Optional[Dict[str, Any]] = None,
    telemetry_frame: Optional[Dict[str, Any]] = None,
    issuer_did: str = "did:stim:local-proxy",
    axiom_verdict: str = "PASS",
    extra_claims: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Issue a signed JSON-LD Certificate of Attribution (CoA) using Ed25519."""
    if len(private_key_raw) != 32:
        raise ValueError("private_key_raw must be 32 raw Ed25519 bytes")
    pub_multibase = public_key_to_multibase(public_key_raw)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    coa_id = str(uuid.uuid4())

    manifest_sha = canonical_manifest_sha256(manifest) if manifest is not None else None
    artifact_digests: List[str] = []
    if manifest:
        files_obj = manifest.get("files")
        if isinstance(files_obj, list):
            artifact_digests = [
                str(entry["sha256"])
                for entry in files_obj
                if isinstance(entry, dict) and entry.get("sha256")
            ]
        elif isinstance(files_obj, dict):
            artifact_digests = [
                str(entry["sha256"])
                for _path, entry in sorted(files_obj.items())
                if isinstance(entry, dict) and entry.get("sha256")
            ]
    merkle_root = compute_merkle_root(artifact_digests)

    sample = telemetry_frame.get("sample", {}) if isinstance(telemetry_frame, dict) else {}
    telemetry_summary = {
        "sequence": telemetry_frame.get("sequence") if isinstance(telemetry_frame, dict) else None,
        "timestamp_utc": sample.get("timestamp_utc"),
        "max_temp_c": sample.get("max_temp_c"),
        "total_watts": sample.get("total_watts"),
        "frame_hmac": telemetry_frame.get("hmac_sha256") if isinstance(telemetry_frame, dict) else None,
    }

    subject: Dict[str, Any] = {
        "leaseId": lease_receipt.get("lease_id"),
        "sessionId": lease_receipt.get("session_id"),
        "leaseState": lease_receipt.get("state"),
        "flopsConsumed": lease_receipt.get("flops_consumed"),
        "maxFlopsBudget": lease_receipt.get("max_flops_budget"),
        "manifestSha256": manifest_sha,
        "merkleRoot": merkle_root,
        "artifactCount": len(artifact_digests),
        "axiomVerdict": axiom_verdict,
        "telemetrySummary": telemetry_summary,
    }
    if extra_claims:
        subject["claims"] = dict(extra_claims)

    doc: Dict[str, Any] = {
        "@context": [
            "https://www.w3.org/2018/credentials/v1",
            "https://stim.myceliate.local/contexts/coa-v1.jsonld",
        ],
        "id": f"urn:stim:coa:{coa_id}",
        "type": ["VerifiableCredential", "CertificateOfAttribution"],
        "schemaVersion": "1.0.0",
        "issuer": issuer_did,
        "issuanceDate": now_iso,
        "credentialSubject": subject,
    }

    canonical_bytes = _canonical_unsigned_bytes(doc)
    signature = Ed25519PrivateKey.from_private_bytes(private_key_raw).sign(canonical_bytes)
    doc["proof"] = {
        "type": "Ed25519Signature2020",
        "created": now_iso,
        "verificationMethod": f"{issuer_did}#key-1",
        "publicKeyMultibase": pub_multibase,
        "proofPurpose": "assertionMethod",
        "canonicalSha256": hashlib.sha256(canonical_bytes).hexdigest(),
        "proofValue": "z" + b58encode(signature),
    }
    return doc


def verify_coa_offline(
    coa_doc: Dict[str, Any],
    *,
    expected_public_key_multibase: Optional[str] = None,
    expected_manifest_sha256: Optional[str] = None,
    require_active_lease: bool = True,
) -> Tuple[bool, str]:
    """Verify an Ed25519-signed CoA offline without network calls."""
    if not isinstance(coa_doc, dict):
        return False, "CoA payload must be a JSON object"
    proof = coa_doc.get("proof")
    subject = coa_doc.get("credentialSubject")
    if not isinstance(proof, dict) or not isinstance(subject, dict):
        return False, "CoA missing required 'proof' or 'credentialSubject' object"

    if proof.get("type") != "Ed25519Signature2020":
        return False, f"Unsupported CoA proof type: {proof.get('type')}"

    pub_mb = proof.get("publicKeyMultibase")
    proof_val = proof.get("proofValue")
    if not isinstance(pub_mb, str) or not isinstance(proof_val, str) or not proof_val.startswith("z"):
        return False, "CoA proof missing multibase publicKeyMultibase or proofValue"

    if expected_public_key_multibase is not None and pub_mb != expected_public_key_multibase:
        return False, "CoA publicKeyMultibase does not match pinned key"

    try:
        pub_raw = multibase_to_public_key(pub_mb)
        sig_raw = b58decode(proof_val[1:])
    except ValueError as exc:
        return False, f"Malformed multibase key or signature: {exc}"

    canonical_bytes = _canonical_unsigned_bytes(coa_doc)
    expected_canonical_sha = proof.get("canonicalSha256")
    actual_canonical_sha = hashlib.sha256(canonical_bytes).hexdigest()
    if expected_canonical_sha and expected_canonical_sha != actual_canonical_sha:
        return False, "CoA canonicalSha256 mismatch"

    try:
        Ed25519PublicKey.from_public_bytes(pub_raw).verify(sig_raw, canonical_bytes)
    except InvalidSignature:
        return False, "Ed25519 CoA signature verification failed"

    if expected_manifest_sha256 is not None:
        if subject.get("manifestSha256") != expected_manifest_sha256:
            return False, (
                f"CoA manifestSha256 mismatch: expected {expected_manifest_sha256}, "
                f"got {subject.get('manifestSha256')}"
            )

    if require_active_lease:
        lease_state = subject.get("leaseState")
        if lease_state in TERMINAL_LEASE_STATES or lease_state not in VALID_LEASE_STATES:
            return False, f"CoA leaseState is non-executable: {lease_state}"

    return True, "OK"

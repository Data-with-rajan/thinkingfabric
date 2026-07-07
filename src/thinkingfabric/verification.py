"""Tool Receipts — lightweight signed attestations of what one capability
call actually did, as a practical alternative to full zero-knowledge proof
of computation. Real ZK-verified inference is genuine research, but its
proving overhead (measured at 10,000-100,000x plain inference) rules it out
for interactive tool calls; a receipt doesn't cryptographically prove the
computation was performed correctly, only that whoever holds the signing
key attests these are the real recorded facts of one call — cheap enough
to attach to every call, unlike a ZK proof.

Each `Receipt` is a real Ed25519 signature (reusing `signing.py`'s key
handling, not new crypto) over a hash of that call's arguments, a hash of
its output, the measured latency, and a timestamp. Receipts for the same
capability@version are chained: each one embeds the hash of the receipt
before it, so silently altering or deleting an entry from the middle of the
log breaks every signature verification after it, not just that one row.

`VerificationBackend` is a Protocol — same pattern as `RegistryBackend` /
`ProtocolAdapter` / `LlmProvider` / `EmbeddingProvider` elsewhere in this
codebase — specifically so a stronger mechanism (TEE attestation, for
capabilities that need hardware-backed guarantees a signed log can't give)
could be added later without touching call sites that just want "verify
this receipt chain." `SignedLogVerification` is the one real, tested
implementation shipped today.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, runtime_checkable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from thinkingfabric.registry import DEFAULT_REGISTRY_DIR
from thinkingfabric.signing import public_key_from_b64, public_key_to_b64

_RECEIPT_LOG_FILENAME = "_receipts.jsonl"


def content_hash(value: object) -> str:
    """A stable sha256 hex digest over a JSON-canonicalized value — used for
    both `inputs_hash` and `output_hash` so a receipt never has to embed the
    (potentially large, potentially sensitive) actual arguments/output, only
    a fingerprint of them. Public (not `_content_hash`) because
    `reproducibility.py` reuses this exact hashing scheme for its
    `output_hash` field, rather than duplicating it."""
    blob = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


@dataclass
class Receipt:
    capability_id: str
    version: str
    inputs_hash: str
    output_hash: str
    latency_ms: float
    timestamp: str
    prev_receipt_hash: str  # "" for the first receipt in a capability@version's chain
    public_key_b64: str
    signature_b64: str

    def canonical_bytes(self) -> bytes:
        """Deterministic bytes signed/verified — every field except the
        signature itself, same JSON-canonicalization approach as
        `signing.py::canonical_bytes`."""
        payload = {
            "capability_id": self.capability_id,
            "version": self.version,
            "inputs_hash": self.inputs_hash,
            "output_hash": self.output_hash,
            "latency_ms": self.latency_ms,
            "timestamp": self.timestamp,
            "prev_receipt_hash": self.prev_receipt_hash,
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def receipt_hash(self) -> str:
        """What the *next* receipt in this chain embeds as its
        `prev_receipt_hash` — a hash of the signed content, not the
        signature bytes, so it's stable and independently recomputable."""
        return hashlib.sha256(self.canonical_bytes()).hexdigest()

    def to_dict(self) -> dict:
        return {
            "capability_id": self.capability_id,
            "version": self.version,
            "inputs_hash": self.inputs_hash,
            "output_hash": self.output_hash,
            "latency_ms": self.latency_ms,
            "timestamp": self.timestamp,
            "prev_receipt_hash": self.prev_receipt_hash,
            "public_key": self.public_key_b64,
            "signature": self.signature_b64,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Receipt:
        return cls(
            capability_id=data["capability_id"],
            version=data["version"],
            inputs_hash=data["inputs_hash"],
            output_hash=data["output_hash"],
            latency_ms=data["latency_ms"],
            timestamp=data["timestamp"],
            prev_receipt_hash=data["prev_receipt_hash"],
            public_key_b64=data["public_key"],
            signature_b64=data["signature"],
        )


@dataclass
class ChainVerificationResult:
    valid: bool
    reason: str
    length: int = 0


@runtime_checkable
class VerificationBackend(Protocol):
    def record(
        self, capability_id: str, version: str, arguments: dict, output: object, latency_ms: float, private_key: Ed25519PrivateKey
    ) -> Receipt: ...

    def chain(self, capability_id: str, version: str) -> list[Receipt]: ...

    def verify_chain(self, capability_id: str, version: str) -> ChainVerificationResult: ...


class SignedLogVerification:
    """Real, tested `VerificationBackend`: an append-only `.jsonl` log next
    to the registry (same directory/pattern as `history.py`'s execution
    log), one line per receipt. Cheap enough to call on every execution."""

    def __init__(self, registry_dir: Path = DEFAULT_REGISTRY_DIR):
        self.registry_dir = registry_dir

    def _log_path(self) -> Path:
        return self.registry_dir / _RECEIPT_LOG_FILENAME

    def record(
        self, capability_id: str, version: str, arguments: dict, output: object, latency_ms: float, private_key: Ed25519PrivateKey
    ) -> Receipt:
        existing = self.chain(capability_id, version)
        prev_hash = existing[-1].receipt_hash() if existing else ""

        receipt = Receipt(
            capability_id=capability_id,
            version=version,
            inputs_hash=content_hash(arguments),
            output_hash=content_hash(output),
            latency_ms=latency_ms,
            timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            prev_receipt_hash=prev_hash,
            public_key_b64=public_key_to_b64(private_key.public_key()),
            signature_b64="",
        )
        signature_bytes = private_key.sign(receipt.canonical_bytes())
        receipt.signature_b64 = base64.b64encode(signature_bytes).decode("ascii")

        self.registry_dir.mkdir(parents=True, exist_ok=True)
        with self._log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(receipt.to_dict()) + "\n")
        return receipt

    def chain(self, capability_id: str, version: str) -> list[Receipt]:
        path = self._log_path()
        if not path.exists():
            return []
        receipts = []
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue  # tolerate a torn last line from an interrupted append, same as history.py
                if data.get("capability_id") == capability_id and data.get("version") == version:
                    receipts.append(Receipt.from_dict(data))
        return receipts

    def verify_chain(self, capability_id: str, version: str) -> ChainVerificationResult:
        """Walks the chain in recorded order, checking two independent
        things per receipt: its signature is genuinely valid for its own
        content, and its `prev_receipt_hash` genuinely matches the receipt
        before it. Either failing means the log has been tampered with or
        corrupted — the specific index and reason are reported, not just
        pass/fail, so an operator knows where to start looking."""
        chain = self.chain(capability_id, version)
        if not chain:
            return ChainVerificationResult(valid=True, reason="no receipts recorded yet", length=0)

        expected_prev = ""
        for i, receipt in enumerate(chain):
            if receipt.prev_receipt_hash != expected_prev:
                return ChainVerificationResult(
                    valid=False,
                    reason=f"receipt {i} breaks the chain: expected prev_receipt_hash {expected_prev!r}, got {receipt.prev_receipt_hash!r}",
                    length=i,
                )
            try:
                public_key = public_key_from_b64(receipt.public_key_b64)
                signature_bytes = base64.b64decode(receipt.signature_b64)
                public_key.verify(signature_bytes, receipt.canonical_bytes())
            except (InvalidSignature, ValueError) as e:
                return ChainVerificationResult(valid=False, reason=f"receipt {i} has an invalid signature: {e}", length=i)
            expected_prev = receipt.receipt_hash()

        return ChainVerificationResult(valid=True, reason=f"chain of {len(chain)} receipt(s) verified", length=len(chain))

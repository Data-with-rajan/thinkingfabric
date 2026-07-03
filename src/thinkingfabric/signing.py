"""Real Ed25519 signing for Capability Contracts (WHITEPAPER.md §11,
"every asset is signed"). Uses the `cryptography` library — no
hand-rolled crypto.

Scope, stated plainly: a valid signature proves the contract's content
hasn't changed since signing, and that whoever holds the private key for
the embedded `public_key` produced it. It does NOT prove that public key
belongs to the claimed `publisher` — attributing a key to a real-world
identity is a key-discovery/trust-anchor problem (same one SSH's
trust-on-first-use and PGP's web-of-trust each solve differently) that's
out of scope for this phase. Don't oversell what verification means.
"""

from __future__ import annotations

import base64
import copy
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

DEFAULT_KEY_DIR = Path.home() / ".thinkingfabric" / "keys"


class SignatureError(Exception):
    """Raised for signing/verification failures, with a human-readable reason."""


@dataclass
class VerificationResult:
    valid: bool
    reason: str
    public_key_b64: str | None = None
    signed_at: str | None = None


def canonical_bytes(contract: dict) -> bytes:
    """Deterministic bytes to sign/verify: every field except `signature`
    itself, JSON-serialized with sorted keys and no extraneous whitespace.
    Using JSON (not the YAML the contract is stored as) sidesteps YAML
    formatting/comment/key-order differences that would otherwise make a
    byte-identical round-trip through re-serialization unreliable."""
    payload = {k: v for k, v in contract.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def generate_keypair() -> tuple[Ed25519PrivateKey, Ed25519PublicKey]:
    private_key = Ed25519PrivateKey.generate()
    return private_key, private_key.public_key()


def save_private_key(private_key: Ed25519PrivateKey, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    path.write_bytes(pem)
    try:
        path.chmod(0o600)  # best-effort on POSIX; NTFS ACLs on Windows don't honor this bit
    except OSError:
        pass


def load_private_key(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SignatureError(f"{path} is not an Ed25519 private key")
    return key


def public_key_to_b64(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def public_key_from_b64(value: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(value))


def sign_contract(contract: dict, private_key: Ed25519PrivateKey) -> dict:
    """Return a copy of `contract` with a `signature` block populated —
    never mutates the input."""
    signed = copy.deepcopy(contract)
    signed.pop("signature", None)
    message = canonical_bytes(signed)
    signature_bytes = private_key.sign(message)
    signed["signature"] = {
        "algorithm": "ed25519",
        "public_key": public_key_to_b64(private_key.public_key()),
        "value": base64.b64encode(signature_bytes).decode("ascii"),
        "signed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return signed


def verify_contract(contract: dict) -> VerificationResult:
    """Verify an embedded signature. Never raises for a missing/invalid
    signature — that's a normal (if untrusted) outcome, reflected in the
    returned VerificationResult, not an exception."""
    sig_block = contract.get("signature")
    if not sig_block:
        return VerificationResult(valid=False, reason="contract has no signature block")

    if sig_block.get("algorithm") != "ed25519":
        return VerificationResult(valid=False, reason=f"unsupported algorithm {sig_block.get('algorithm')!r}")

    try:
        public_key = public_key_from_b64(sig_block["public_key"])
        signature_bytes = base64.b64decode(sig_block["value"])
    except (KeyError, ValueError) as e:
        return VerificationResult(valid=False, reason=f"malformed signature block: {e}")

    unsigned = {k: v for k, v in contract.items() if k != "signature"}
    message = canonical_bytes(unsigned)

    try:
        public_key.verify(signature_bytes, message)
    except InvalidSignature:
        return VerificationResult(
            valid=False,
            reason="signature does not match contract content — tampered, or signed with a different key",
            public_key_b64=sig_block.get("public_key"),
            signed_at=sig_block.get("signed_at"),
        )

    return VerificationResult(
        valid=True,
        reason="signature verified",
        public_key_b64=sig_block.get("public_key"),
        signed_at=sig_block.get("signed_at"),
    )

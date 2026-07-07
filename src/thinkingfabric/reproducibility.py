"""Reproducibility Manifest — freezes exactly what one capability call did
so it can be proven to still behave the same way months later, the gap this
project's ARCHITECTURE.md flags repeatedly: "model drift, a silently-updated
wrapped server, or a re-published capability contract can all change a
run's outcome without anything *erroring*." No other ThinkingFabric layer
catches that, because none of them compare a past run to a future one —
Execution Contract checks one run against its own declared constraints,
Eval Suite checks a capability against labeled test cases, but nothing
freezes "this exact call, on this exact day" and re-checks it later.

Built entirely from primitives this project already has: `signing.py`'s
Ed25519 signing (a manifest is signed the same way a Capability Contract
is), `verification.py`'s `content_hash()` (a manifest's `output_hash` uses
the exact same hashing scheme Tool Receipts already use), and
`runtime.execute()` (both `freeze()` and `replay()` call the real wrapped
tool, never simulate it).

`freeze()` executes a capability for real right now and records the result
as a signed manifest, pinning:
  - the resolved capability@version
  - a hash of the Capability Contract's own content at this moment
    (`contract_hash`) — so a contract edit since freezing is detectable
    even if the wrapped tool's behavior hasn't changed
  - the exact arguments used
  - a hash of the exact output produced (`output_hash`)
  - optionally, if this call was originally routed by `tf ask`, the exact
    model identifier and query — an alias like "the router's default
    model" can silently repoint to a different underlying model over time,
    which `tf ask` itself has no way to detect since it always resolves
    the alias fresh

`replay()` re-resolves the same capability@version, re-executes with the
same pinned arguments, and reports two independent things: whether the
contract's content has drifted since freezing, and whether the output hash
still matches. Either drifting doesn't necessarily mean something is
"wrong" — a capability legitimately gets better over time — but it means
the specific claim "this reproduces exactly" is false, and a caller
deciding whether to trust an old result gets to see why, not just a
pass/fail.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from importlib import resources
from pathlib import Path

import jsonschema
from rich.table import Table

from thinkingfabric import _yaml, registry, runtime, signing
from thinkingfabric.verification import SignedLogVerification, content_hash


class ReproducibilityError(Exception):
    """Raised for Reproducibility Manifest schema or resolution failures.
    Carries every error found, not just the first."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@lru_cache(maxsize=1)
def load_schema() -> dict:
    raw = resources.files("thinkingfabric.schemas").joinpath("reproducibility.schema.json").read_text()
    return json.loads(raw)


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = load_schema()
    return jsonschema.validators.validator_for(schema)(schema)


def validate_schema(manifest: dict) -> None:
    """Validate a Reproducibility Manifest dict against the schema. Raises
    ReproducibilityError with every violation found."""
    errors = sorted(_validator().iter_errors(manifest), key=lambda e: list(e.path))
    if errors:
        messages = []
        for e in errors:
            location = "/".join(str(p) for p in e.path) or "<root>"
            messages.append(f"{location}: {e.message}")
        raise ReproducibilityError(messages)


def load_manifest_file(path: str | Path) -> dict:
    """Parse a .yaml/.yml/.json Reproducibility Manifest file into a dict.
    Does not validate — call `validate_schema` or `load_and_validate` for
    that."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        data = _yaml.load(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unrecognized manifest file extension: {path.suffix} (expected .yaml/.yml/.json)")
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON/YAML object")
    return data


def load_and_validate(path: str | Path) -> dict:
    """Load a Reproducibility Manifest file and validate its schema. Raises
    ReproducibilityError on failure."""
    manifest = load_manifest_file(path)
    validate_schema(manifest)
    return manifest


def _contract_hash(contract: dict) -> str:
    """sha256 over the contract's canonical bytes — reuses
    `signing.canonical_bytes()` (which already strips the `signature` field
    before serializing) rather than re-deriving that stripping logic here."""
    return hashlib.sha256(signing.canonical_bytes(contract)).hexdigest()


def freeze(
    capability_id: str,
    arguments: dict,
    registry_dir: Path = registry.DEFAULT_REGISTRY_DIR,
    version: str | None = None,
    manifest_id: str | None = None,
    description: str | None = None,
    model_identifier: str | None = None,
    query: str | None = None,
    record_receipt_key=None,
) -> tuple[dict, runtime.ExecutionResult]:
    """Resolve `capability_id`[@version], execute it for real with
    `arguments`, and return an (unsigned) Reproducibility Manifest dict
    alongside the raw `ExecutionResult` — sign it with `signing.sign_contract`
    before persisting, the same two-step flow `tf sign` already uses for
    Capability Contracts. Also records a Tool Receipt if `record_receipt_key`
    is given (an Ed25519PrivateKey), chained the same way `tf run
    --sign-receipt` already does — freezing an execution is still a real
    execution, so it counts as one.

    Raises ReproducibilityError if capability_id doesn't resolve to a
    published capability."""
    contract = registry.get(capability_id, version, registry_dir)
    if contract is None:
        pinned = f"{capability_id}@{version}" if version else capability_id
        raise ReproducibilityError([f"capability_id '{pinned}' matches no published capability in {registry_dir}"])

    result = runtime.execute(contract, arguments)

    if record_receipt_key is not None:
        backend = SignedLogVerification(registry_dir)
        backend.record(contract["id"], contract["version"], arguments, result.output, result.latency_ms, record_receipt_key)

    manifest: dict = {
        "manifest_id": manifest_id or f"repro.{contract['id']}",
        "version": "1.0.0",
        "capability_id": contract["id"],
        "capability_version": contract["version"],
        "contract_hash": _contract_hash(contract),
        "arguments": arguments,
        "output_hash": content_hash(result.output),
        "frozen_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if description:
        manifest["description"] = description
    if model_identifier or query:
        model_block: dict = {}
        if model_identifier:
            model_block["identifier"] = model_identifier
        if query:
            model_block["query"] = query
            model_block["query_hash"] = content_hash(query)
        manifest["model"] = model_block

    return manifest, result


@dataclass
class ReplayResult:
    manifest: dict
    capability: dict
    result: runtime.ExecutionResult
    contract_hash_now: str
    output_hash_now: str
    contract_match: bool
    output_match: bool
    latency_then_ms: float | None = None
    extra: dict = field(default_factory=dict)

    @property
    def reproducible(self) -> bool:
        """True only if the contract hasn't drifted, the output hash still
        matches, AND the replayed call itself didn't error — all three, the
        same "more than one thing has to hold" discipline Execution
        Contract's `succeeded` property already uses."""
        return self.contract_match and self.output_match and not self.result.is_error

    def to_dict(self) -> dict:
        return {
            "manifest_id": self.manifest["manifest_id"],
            "capability": f"{self.capability['id']}@{self.capability['version']}",
            "reproducible": self.reproducible,
            "contract_match": self.contract_match,
            "output_match": self.output_match,
            "is_error": self.result.is_error,
            "output": self.result.output,
            "latency_ms": self.result.latency_ms,
            "contract_hash_now": self.contract_hash_now,
            "output_hash_now": self.output_hash_now,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


def replay(
    manifest: dict,
    registry_dir: Path = registry.DEFAULT_REGISTRY_DIR,
    record_receipt_key=None,
) -> ReplayResult:
    """Re-resolve the manifest's pinned capability@version, re-execute with
    its pinned arguments, and report whether the contract has drifted and
    whether the output still matches. Raises ReproducibilityError if the
    pinned capability@version no longer resolves at all — that's a
    stronger form of drift than a content change, and isn't something a
    hash comparison can express."""
    capability_id = manifest["capability_id"]
    capability_version = manifest["capability_version"]
    contract = registry.get(capability_id, capability_version, registry_dir)
    if contract is None:
        raise ReproducibilityError(
            [f"pinned capability '{capability_id}@{capability_version}' no longer resolves in {registry_dir} — cannot replay"]
        )

    contract_hash_now = _contract_hash(contract)
    contract_match = contract_hash_now == manifest["contract_hash"]

    result = runtime.execute(contract, manifest["arguments"])

    if record_receipt_key is not None:
        backend = SignedLogVerification(registry_dir)
        backend.record(contract["id"], contract["version"], manifest["arguments"], result.output, result.latency_ms, record_receipt_key)

    output_hash_now = content_hash(result.output)
    output_match = output_hash_now == manifest["output_hash"]

    return ReplayResult(
        manifest=manifest,
        capability=contract,
        result=result,
        contract_hash_now=contract_hash_now,
        output_hash_now=output_hash_now,
        contract_match=contract_match,
        output_match=output_match,
    )


def render(manifest: dict) -> Table:
    """Rich Table summary of a Reproducibility Manifest, mirroring
    execution_contract.render()."""
    table = Table(title=f"Reproducibility Manifest — {manifest.get('manifest_id')}@{manifest.get('version')}", show_header=False)
    table.add_column("field", style="bold")
    table.add_column("value")

    table.add_row("Description", manifest.get("description", "—"))
    table.add_row("Capability", f"{manifest.get('capability_id')}@{manifest.get('capability_version')}")
    table.add_row("Arguments", str(manifest.get("arguments", {})))
    table.add_row("Contract hash", manifest.get("contract_hash", "—")[:16] + "...")
    table.add_row("Output hash", manifest.get("output_hash", "—")[:16] + "...")
    model = manifest.get("model") or {}
    table.add_row("Routed via tf ask", "yes" if model else "no")
    if model:
        table.add_row("Model identifier", model.get("identifier", "—"))
        table.add_row("Original query", model.get("query", "—"))
    table.add_row("Frozen at", manifest.get("frozen_at", "—"))
    table.add_row("Signed", "yes" if manifest.get("signature") else "no")

    return table

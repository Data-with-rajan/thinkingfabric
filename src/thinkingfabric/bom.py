"""AI-BOM — a real, generated Bill of Materials for a Capability Contract,
in the CycloneDX JSON shape (one of the two standards actually competing
for AI/ML-BOM dominance, alongside SPDX). The G7 Cybersecurity Working
Group published minimum elements for an AI-specific BOM in May 2026; a
recent security survey proposes an "Agent Bill of Materials" (ABOM)
covering model weights, training provenance, and connected tool servers,
explicitly noting no tooling prototype exists yet for it. `tf bom show` is
a real, generated, signable prototype of exactly that gap.

Built entirely from fields this project already has (`wraps`,
`dependencies`, `license`, `publisher`) plus two new, honestly-optional
ones a publisher can declare only if they actually apply:
`model_dependency` (this capability's execution ultimately calls an AI
model, not just a deterministic tool) and `training_data_ref` (that
model's training data provenance, if known). Neither is required, neither
is verified — self-declared, same honesty caveat as the existing `trust`
block.

Signing reuses `signing.py`'s `sign_contract()`/`verify_contract()`
unmodified: they operate on any dict with a `signature` field, nothing
Capability-Contract-schema-specific, so "this BOM hasn't been silently
altered since it was generated" is a real, checkable claim for a BOM too,
not new crypto code.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from thinkingfabric.registry import DEFAULT_REGISTRY_DIR, LocalFileRegistry, RegistryBackend


def build_bom(contract: dict, registry_dir: Path = DEFAULT_REGISTRY_DIR, registry_backend: RegistryBackend | None = None) -> dict:
    """Build a CycloneDX-shaped BOM dict for `contract`. Dependency
    resolution status (resolved vs. missing) reuses the exact same
    `backend.search(dep_id)` check the Planner already enforces via
    `capability_graph.missing_dependencies` — not re-derived separately."""
    backend = registry_backend or LocalFileRegistry(registry_dir)
    capability_id = contract["id"]
    version = contract["version"]

    components: list[dict] = []

    wraps = contract.get("wraps") or {}
    if wraps.get("reference"):
        components.append(
            {
                "type": "application",
                "name": wraps["reference"],
                "bom-ref": f"wraps:{wraps['reference']}",
                "description": f"Wrapped {wraps.get('protocol', 'unknown')} server/agent this capability executes against.",
            }
        )

    model_dep = contract.get("model_dependency")
    if model_dep:
        components.append(
            {
                "type": "machine-learning-model",
                "name": model_dep.get("name", "unknown"),
                "version": model_dep.get("version"),
                "publisher": model_dep.get("provider"),
                "bom-ref": f"model:{model_dep.get('name', 'unknown')}",
            }
        )

    training_ref = contract.get("training_data_ref")
    if training_ref:
        components.append(
            {
                "type": "data",
                "name": "training-data",
                "bom-ref": "training-data",
                "description": training_ref,
            }
        )

    depends_on: list[str] = []
    for dep_id in contract.get("dependencies", []) or []:
        resolved = backend.search(dep_id)
        status = "resolved" if resolved else "MISSING"
        components.append(
            {
                "type": "application",
                "name": dep_id,
                "bom-ref": f"capability:{dep_id}",
                "description": f"Declared capability dependency ({status} in registry).",
            }
        )
        depends_on.append(f"capability:{dep_id}")

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {
                "type": "application",
                "name": capability_id,
                "version": version,
                "publisher": contract.get("publisher"),
                "licenses": [{"license": {"id": contract["license"]}}] if contract.get("license") else [],
            },
        },
        "components": components,
        "dependencies": [{"ref": capability_id, "dependsOn": depends_on}] if depends_on else [],
    }


def diff_bom(old_bom: dict, new_bom: dict) -> dict:
    """Compare two BOMs for the same capability — typically one generated
    and signed earlier, one freshly regenerated via `build_bom()` right
    now — and report exactly what changed. This is what makes a BOM
    something other than inert documentation: generating one is necessary
    but not sufficient, since nothing checks it against anything unless a
    later BOM is diffed against it. Scoped honestly: this catches metadata
    drift (the contract's `wraps`/`dependencies`/`license`/
    `model_dependency`/`training_data_ref` changed since the BOM was
    signed) — it does NOT catch a wrapped server quietly behaving
    differently from what it declares at runtime, which would need real
    network/process monitoring of the spawned subprocess, a materially
    bigger feature than a document diff (see SECURITY.md).

    Ignores `serialNumber` (a fresh random UUID every call to `build_bom()`)
    and `metadata.timestamp` (the generation time) — neither is drift,
    they're just per-generation document bookkeeping that always differs
    between two otherwise-identical BOMs.
    """
    old_meta = old_bom.get("metadata", {}).get("component", {}) or {}
    new_meta = new_bom.get("metadata", {}).get("component", {}) or {}

    metadata_changes = {}
    for field in ("name", "version", "publisher", "licenses"):
        if old_meta.get(field) != new_meta.get(field):
            metadata_changes[field] = {"old": old_meta.get(field), "new": new_meta.get(field)}

    old_components = {c["bom-ref"]: c for c in old_bom.get("components", []) or []}
    new_components = {c["bom-ref"]: c for c in new_bom.get("components", []) or []}

    added = [new_components[ref] for ref in new_components.keys() - old_components.keys()]
    removed = [old_components[ref] for ref in old_components.keys() - new_components.keys()]
    changed_components = [
        {"bom-ref": ref, "old": old_components[ref], "new": new_components[ref]}
        for ref in old_components.keys() & new_components.keys()
        if old_components[ref] != new_components[ref]
    ]

    return {
        "changed": bool(metadata_changes or added or removed or changed_components),
        "metadata_changes": metadata_changes,
        "added_components": added,
        "removed_components": removed,
        "changed_components": changed_components,
    }

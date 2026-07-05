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

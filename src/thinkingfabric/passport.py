"""Capability Passport — a single aggregated answer to "can I trust this
capability?", built entirely from signals this project already computes
separately: `trust.py`'s computed Trust Score, `bom.py`'s CycloneDX SBOM,
`capability_graph.py`'s dependencies/specializes/composes resolution,
`verification.py`'s Tool Receipt chain, and `history.py`'s real execution
success rate.

This module computes nothing new — it's a read-only aggregation layer over
five existing modules, exactly the way `tf passport show` is a UX
convenience over five existing CLI commands (`tf trust`... via `tf profile`,
`tf bom show`, `tf graph show`, `tf receipts chain/verify`), not a new trust
mechanism. Framed as "identity, trust, evaluations, SBOM, permissions,
graph position, and receipts, in one place" per WHITEPAPER.md's Capability
Profile idea, extended to include the graph/receipts/SBOM signals that
didn't exist when profile.py was first written.
"""

from __future__ import annotations

from pathlib import Path

from rich.table import Table

from thinkingfabric import bom as bom_lib
from thinkingfabric import capability_graph, history, verification
from thinkingfabric.registry import DEFAULT_REGISTRY_DIR, LocalFileRegistry, RegistryBackend
from thinkingfabric.trust import compute_trust


def build_passport(
    contract: dict,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    registry_backend: RegistryBackend | None = None,
) -> dict:
    """Aggregate everything ThinkingFabric already knows about `contract`
    into one dict. `registry_backend` lets a caller point this at a remote
    registry the same way `bom.build_bom`/`capability_graph` already do;
    defaults to a `LocalFileRegistry` over `registry_dir`."""
    backend = registry_backend or LocalFileRegistry(registry_dir)
    capability_id = contract["id"]
    version = contract["version"]

    success_rate = history.success_rate(capability_id, version, registry_dir)
    breakdown = compute_trust(contract, history_success_rate=success_rate)

    receipts_backend = verification.SignedLogVerification(registry_dir)
    chain = receipts_backend.chain(capability_id, version)
    chain_verification = receipts_backend.verify_chain(capability_id, version)

    all_contracts = backend.list_all()

    return {
        "capability": f"{capability_id}@{version}",
        "identity": {
            "publisher": contract.get("publisher"),
            "license": contract.get("license"),
            "lifecycle": contract.get("lifecycle"),
        },
        "trust": {
            "computed_score": breakdown.computed_score,
            "declared_score": breakdown.declared_score,
            "divergence_warning": breakdown.divergence_warning(),
            "signature_present": breakdown.signature_present,
            "signature_valid": breakdown.signature_component == 1.0,
        },
        "evaluations": {
            "benchmarks": contract.get("quality", {}).get("benchmarks", []) or [],
        },
        "permissions": contract.get("permissions", []) or [],
        "sbom": bom_lib.build_bom(contract, registry_dir, registry_backend=backend),
        "graph": {
            "dependencies": {
                "declared": contract.get("dependencies", []) or [],
                "missing": capability_graph.missing_dependencies(contract, backend),
            },
            "specializes": {
                "declared": contract.get("specializes"),
                "missing_target": capability_graph.missing_specializes_target(contract, backend),
            },
            "composes": {
                "declared": contract.get("composes", []) or [],
                "missing": capability_graph.missing_composition_members(contract, backend),
            },
            "specialized_by": capability_graph.list_specializations(capability_id, all_contracts),
        },
        "receipts": {
            "chain_length": len(chain),
            "verified": chain_verification.valid,
            "reason": chain_verification.reason,
        },
        "history": {
            "success_rate": success_rate,
        },
    }


def render(passport: dict) -> list[Table]:
    """Rich Tables summarizing a passport — a list because a passport
    covers more distinct sections than fit legibly in one table, the same
    reasoning `graph_show`'s multi-section rendering already uses."""
    tables: list[Table] = []

    identity = passport["identity"]
    trust = passport["trust"]
    identity_table = Table(title=f"Capability Passport — {passport['capability']}", show_header=False)
    identity_table.add_column("field", style="bold")
    identity_table.add_column("value")
    identity_table.add_row("Publisher", str(identity.get("publisher") or "—"))
    identity_table.add_row("License", str(identity.get("license") or "—"))
    identity_table.add_row("Lifecycle", str(identity.get("lifecycle") or "—"))
    trust_str = f"{trust['computed_score']:.0f} / 100 (computed"
    if trust.get("declared_score") is not None:
        trust_str += f"; {trust['declared_score']:.0f} declared"
    trust_str += ")"
    identity_table.add_row("Trust", trust_str)
    if trust.get("divergence_warning"):
        identity_table.add_row("[red]Warning[/red]", f"[red]{trust['divergence_warning']}[/red]")
    if trust["signature_present"]:
        identity_table.add_row("Signature", "signed & verified" if trust["signature_valid"] else "[red]signed but INVALID[/red]")
    else:
        identity_table.add_row("Signature", "unsigned")
    identity_table.add_row("Permissions", ", ".join(passport["permissions"]) or "none")
    success_rate = passport["history"]["success_rate"]
    identity_table.add_row("Real execution success rate", f"{success_rate:.1%}" if success_rate is not None else "no history yet")
    tables.append(identity_table)

    benchmarks = passport["evaluations"]["benchmarks"]
    eval_table = Table(title="Evaluations", show_header=True)
    eval_table.add_column("name")
    eval_table.add_column("score")
    eval_table.add_column("n")
    if benchmarks:
        for b in benchmarks:
            eval_table.add_row(b.get("name", "—"), f"{b.get('score', 0):.1%}", str(b.get("n", "?")))
    else:
        eval_table.add_row("—", "—", "—")
    tables.append(eval_table)

    graph = passport["graph"]
    graph_table = Table(title="Capability Graph position", show_header=False)
    graph_table.add_column("relationship", style="bold")
    graph_table.add_column("value")
    deps = graph["dependencies"]
    deps_str = ", ".join(deps["declared"]) or "none"
    if deps["missing"]:
        deps_str += f"  [red](MISSING: {', '.join(deps['missing'])})[/red]"
    graph_table.add_row("Dependencies (enforced)", deps_str)
    specializes = graph["specializes"]
    specializes_str = specializes["declared"] or "—"
    if specializes["missing_target"]:
        specializes_str += "  [red](MISSING)[/red]"
    graph_table.add_row("Specializes (descriptive)", specializes_str)
    composes = graph["composes"]
    composes_str = ", ".join(composes["declared"]) or "none"
    if composes["missing"]:
        composes_str += f"  [red](MISSING: {', '.join(composes['missing'])})[/red]"
    graph_table.add_row("Composes (descriptive)", composes_str)
    graph_table.add_row("Specialized by", ", ".join(graph["specialized_by"]) or "none")
    tables.append(graph_table)

    receipts = passport["receipts"]
    receipts_table = Table(title="Tool Receipts", show_header=False)
    receipts_table.add_column("field", style="bold")
    receipts_table.add_column("value")
    receipts_table.add_row("Chain length", str(receipts["chain_length"]))
    receipts_table.add_row("Verified", "yes" if receipts["verified"] else "[red]no[/red]")
    receipts_table.add_row("Reason", receipts["reason"])
    tables.append(receipts_table)

    sbom = passport["sbom"]
    sbom_table = Table(title="SBOM (CycloneDX)", show_header=True)
    sbom_table.add_column("component")
    sbom_table.add_column("type")
    if sbom["components"]:
        for c in sbom["components"]:
            sbom_table.add_row(c["name"], c["type"])
    else:
        sbom_table.add_row("—", "—")
    tables.append(sbom_table)

    return tables

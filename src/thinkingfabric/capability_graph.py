"""Capability Graph — real relationship resolution over the `dependencies`,
`specializes`, and `composes` fields every Capability Contract has always
been able to declare in `capability.schema.json`, most of which nothing
ever actually checked until now. That's a real gap, not a hypothetical one:
a contract could declare `dependencies: [some.missing.capability]` and the
Planner would still happily select and run it, since nothing walked that
field.

`dependencies` is a genuine runtime need — ENFORCED via
`missing_dependencies()`, wired into `planner.plan()` as a new rejection
reason, the same enforcement pattern already used for cost/trust/permissions:
a candidate whose declared dependencies don't all resolve is rejected, not
silently selected anyway.

`specializes` ("this is a more specific version of that") and `composes`
("this is built by combining these") are real too — walkable via
`build_specializes_graph()`/`build_composes_graph()`, rendered by
`tf graph show`, and their own unresolved-target checks
(`missing_specializes_target()`/`missing_composition_members()`) — but
deliberately NOT enforced at Planner selection time the way `dependencies`
is: they're descriptive/taxonomic relationships, not a claim that this
capability's execution will fail without the other one existing. `tf graph
show` still flags an unresolved target so a stale reference doesn't go
unnoticed, it just doesn't block selection over it. This is still not the
full semantic graph WHITEPAPER.md §6 describes (similarity scoring,
discovery traversal) — see ARCHITECTURE.md's Building Blocks list for the
honest scope split.
"""

from __future__ import annotations

from thinkingfabric.registry import RegistryBackend


def missing_dependencies(contract: dict, backend: RegistryBackend) -> list[str]:
    """Every declared dependency id that doesn't resolve to at least one
    published capability in `backend` — same dot-hierarchy prefix matching
    as `registry.search()` (a dependency on `github.search` is satisfied by
    a published `github.search.code`), so dependency declarations use the
    exact same id semantics as every other query in this codebase."""
    declared = contract.get("dependencies", []) or []
    return [dep_id for dep_id in declared if not backend.search(dep_id)]


def missing_specializes_target(contract: dict, backend: RegistryBackend) -> str | None:
    """The declared `specializes` target id, if it doesn't resolve to at
    least one published capability — same resolution semantics as
    `missing_dependencies`. Unlike a missing dependency, this is NOT a
    Planner rejection reason (see module docstring): `specializes` is
    descriptive, not a runtime need."""
    target = contract.get("specializes")
    if target and not backend.search(target):
        return target
    return None


def missing_composition_members(contract: dict, backend: RegistryBackend) -> list[str]:
    """Every declared `composes` member id that doesn't resolve — same
    resolution semantics as `missing_dependencies`, same non-enforcement
    reasoning as `missing_specializes_target`."""
    declared = contract.get("composes", []) or []
    return [member_id for member_id in declared if not backend.search(member_id)]


def build_dependency_graph(contracts: list[dict]) -> dict[str, list[str]]:
    """A simple adjacency view: capability id -> its declared dependency
    ids, for every contract in `contracts` (typically `registry.list_all()`'s
    result). This is the real data behind `tf graph show` — not a separate
    storage mechanism, just a read over what's already published."""
    return {c["id"]: list(c.get("dependencies", []) or []) for c in contracts}


def build_specializes_graph(contracts: list[dict]) -> dict[str, list[str]]:
    """capability id -> its declared `specializes` target, wrapped as a
    0-or-1-element list so it shares `build_dependency_graph`'s adjacency
    shape and `detect_cycles()` works against it unmodified — a capability
    can only specialize one other capability, unlike `dependencies`/
    `composes`, which are genuinely multi-valued."""
    return {c["id"]: ([c["specializes"]] if c.get("specializes") else []) for c in contracts}


def build_composes_graph(contracts: list[dict]) -> dict[str, list[str]]:
    """capability id -> its declared `composes` member ids."""
    return {c["id"]: list(c.get("composes", []) or []) for c in contracts}


def list_specializations(capability_id: str, contracts: list[dict]) -> list[str]:
    """Reverse lookup: every capability id that declares
    `specializes: capability_id` exactly — "what specializes this?" rather
    than "what does this specialize?". Exact match, not `registry.search()`'s
    dot-hierarchy prefix matching: `specializes` names one specific parent
    capability, not a category prefix."""
    return [c["id"] for c in contracts if c.get("specializes") == capability_id]


def detect_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Real cycle detection (DFS with a recursion-stack), not just a
    theoretical concern: a capability declaring itself as its own
    dependency, directly or transitively, is a genuine configuration error
    worth surfacing now, rather than something that silently breaks a
    future traversal-based feature. Returns each distinct cycle found, as
    the ordered list of ids forming it."""
    cycles: list[list[str]] = []
    visited: set[str] = set()

    def _visit(node: str, stack: list[str]) -> None:
        if node in stack:
            cycles.append([*stack[stack.index(node):], node])
            return
        if node in visited:
            return
        visited.add(node)
        for neighbor in graph.get(node, []):
            _visit(neighbor, [*stack, node])

    for start in graph:
        _visit(start, [])
    return cycles

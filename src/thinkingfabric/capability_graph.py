"""Capability Graph — real dependency resolution over the `dependencies`
field every Capability Contract has always been able to declare in
`capability.schema.json`, and which nothing has ever actually checked until
now. That's a real gap, not a hypothetical one: a contract could declare
`dependencies: [some.missing.capability]` and the Planner would still
happily select and run it, since nothing walked that field.

This is deliberately NOT the full semantic graph WHITEPAPER.md §6 describes
(relationships beyond depends-on, similarity scoring, discovery traversal)
— just what `dependencies` already, literally means: does everything this
capability needs actually exist in the registry it's being planned against.
See ARCHITECTURE.md's Building Blocks list for the honest scope split.

`missing_dependencies()` is wired into `planner.plan()` as a new rejection
reason, the same enforcement pattern already used for cost/trust/permissions:
a candidate whose declared dependencies don't all resolve is rejected,
not silently selected anyway.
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


def build_dependency_graph(contracts: list[dict]) -> dict[str, list[str]]:
    """A simple adjacency view: capability id -> its declared dependency
    ids, for every contract in `contracts` (typically `registry.list_all()`'s
    result). This is the real data behind `tf graph show` — not a separate
    storage mechanism, just a read over what's already published."""
    return {c["id"]: list(c.get("dependencies", []) or []) for c in contracts}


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

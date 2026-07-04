"""Planner: ranks Registry candidates against constraints and produces an
Execution Trace explaining the decision (WHITEPAPER.md §6).

Permission enforcement (added after a real gap was found: `permissions` in
the schema was declared but never checked anywhere — a contract could claim
`permissions: []` and its launched process still got full, unrestricted
network/filesystem access identical to one that honestly declared
`internet`). `allowed_permissions` defaults to an empty set — secure by
default: a candidate whose contract declares ANY permission is rejected
unless the caller explicitly allows it, the same way max_cost/min_trust
already filter candidates. Capabilities that declare no permissions (like
time-convert.capability.yaml) are unaffected either way, since the empty set
is always a subset of whatever's allowed.

This is a selection-time gate, not OS-level sandboxing — it stops
ThinkingFabric from *choosing* to run something that needs more access than
you've allowed; it can't stop a process you've explicitly allowed from
misusing that access. See README.md "What's real vs. not yet".

Dependency enforcement (capability_graph.py): another real gap found the
same way permissions was — `dependencies` has always been a schema field,
and nothing ever checked whether the ids it names actually resolve to
anything published. A candidate declaring a dependency on a capability
that doesn't exist in the registry is now rejected, same tier as failing
cost/trust/permissions — not a separate opt-in check.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from thinkingfabric import capability_graph, history
from thinkingfabric.contract import contract_key
from thinkingfabric.registry import DEFAULT_REGISTRY_DIR, LocalFileRegistry, RegistryBackend
from thinkingfabric.trust import compute_trust


@dataclass
class CandidateScore:
    id: str
    version: str
    computed_trust: float
    cost_per_call_usd: float | None
    meets_constraints: bool
    rejection_reason: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "version": self.version,
            "computed_trust": self.computed_trust,
            "cost_per_call_usd": self.cost_per_call_usd,
            "meets_constraints": self.meets_constraints,
            "rejection_reason": self.rejection_reason,
        }


@dataclass
class ExecutionTrace:
    query: str
    max_cost: float | None
    min_trust: float | None
    allowed_permissions: frozenset[str] = field(default_factory=frozenset)
    allowed_capability_ids: frozenset[str] | None = None
    candidates: list[CandidateScore] = field(default_factory=list)
    chosen: dict | None = None
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "query": self.query,
            "constraints": {
                "max_cost": self.max_cost,
                "min_trust": self.min_trust,
                "allowed_permissions": sorted(self.allowed_permissions),
                "allowed_capability_ids": sorted(self.allowed_capability_ids) if self.allowed_capability_ids is not None else None,
            },
            "candidates": [c.to_dict() for c in self.candidates],
            "chosen": {"id": self.chosen["id"], "version": self.chosen["version"]} if self.chosen else None,
            "reason": self.reason,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


def plan(
    query: str,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    max_cost: float | None = None,
    min_trust: float | None = None,
    allowed_permissions: frozenset[str] | set[str] = frozenset(),
    allowed_capability_ids: frozenset[str] | set[str] | None = None,
    registry_backend: RegistryBackend | None = None,
) -> ExecutionTrace:
    """Search the registry for `query`, score and filter candidates, and pick
    the best one — highest computed trust, tie-broken by lowest cost.

    `allowed_permissions` defaults to empty: a candidate declaring any
    permission not in this set is rejected, same as failing max_cost/min_trust.

    `allowed_capability_ids` defaults to None, meaning unrestricted — unlike
    `allowed_permissions`, there's no inherent risk in leaving this open, so
    it doesn't default-deny. When a caller (a `behavior.BehaviorSession`)
    passes a concrete set, any candidate whose id isn't in it is rejected.

    `registry_backend` defaults to None, meaning a `LocalFileRegistry` built
    from `registry_dir` — existing callers that only ever passed
    `registry_dir` are unaffected. Passing a `registry_remote.RemoteRegistry`
    instance instead is what actually proves the Planner depends on the
    `RegistryBackend` interface, not a hardcoded local-directory
    implementation (Dependency Inversion, WHITEPAPER.md's Intelligence
    Fabric) — see tests/test_registry_remote.py for a real end-to-end plan
    against a real HTTP registry server, not just a CRUD round-trip.
    """
    allowed_permissions = frozenset(allowed_permissions)
    if allowed_capability_ids is not None:
        allowed_capability_ids = frozenset(allowed_capability_ids)
    backend = registry_backend or LocalFileRegistry(registry_dir)
    candidates = backend.search(query)
    scored: list[tuple[CandidateScore, dict]] = []

    for contract in candidates:
        real_success_rate = history.success_rate(contract["id"], contract["version"], registry_dir)
        trust_breakdown = compute_trust(contract, history_success_rate=real_success_rate)
        cost = contract.get("economics", {}).get("cost_per_call_usd")
        declared_permissions = set(contract.get("permissions", []) or [])

        reasons = []
        if max_cost is not None and cost is not None and cost > max_cost:
            reasons.append(f"cost {cost} > max_cost {max_cost}")
        if min_trust is not None and trust_breakdown.computed_score < min_trust:
            reasons.append(f"computed trust {trust_breakdown.computed_score} < min_trust {min_trust}")
        disallowed = declared_permissions - allowed_permissions
        if disallowed:
            reasons.append(f"requires permissions {sorted(disallowed)} not in allowed_permissions")
        if allowed_capability_ids is not None and contract["id"] not in allowed_capability_ids:
            reasons.append(f"id '{contract['id']}' not in Behavior Contract's allowed_capabilities")
        missing_deps = capability_graph.missing_dependencies(contract, backend)
        if missing_deps:
            reasons.append(f"declared dependencies not found in registry: {missing_deps}")

        score = CandidateScore(
            id=contract["id"],
            version=contract["version"],
            computed_trust=trust_breakdown.computed_score,
            cost_per_call_usd=cost,
            meets_constraints=not reasons,
            rejection_reason="; ".join(reasons) or None,
        )
        scored.append((score, contract))

    eligible = [(s, c) for s, c in scored if s.meets_constraints]

    if not eligible:
        return ExecutionTrace(
            query=query,
            max_cost=max_cost,
            min_trust=min_trust,
            allowed_permissions=allowed_permissions,
            allowed_capability_ids=allowed_capability_ids,
            candidates=[s for s, _ in scored],
            chosen=None,
            reason=(
                f"no candidate met constraints (found {len(scored)} candidate(s) for '{query}')"
                if scored
                else f"no published capability matches '{query}'"
            ),
        )

    eligible.sort(key=lambda pair: (-pair[0].computed_trust, pair[0].cost_per_call_usd or 0.0))
    winner_score, winner_contract = eligible[0]

    reason = (
        f"selected {contract_key(winner_contract)}: highest computed trust "
        f"({winner_score.computed_trust:.1f}) among {len(eligible)} candidate(s) meeting constraints "
        f"(max_cost={max_cost}, min_trust={min_trust}, allowed_permissions={sorted(allowed_permissions)})"
    )

    return ExecutionTrace(
        query=query,
        max_cost=max_cost,
        min_trust=min_trust,
        allowed_permissions=allowed_permissions,
        allowed_capability_ids=allowed_capability_ids,
        candidates=[s for s, _ in scored],
        chosen=winner_contract,
        reason=reason,
    )

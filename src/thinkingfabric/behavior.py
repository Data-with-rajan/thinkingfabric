"""Behavior Contract — governs how an agent may use Capability Contracts:
which capabilities it's allowed to select (`tools.allowed_capabilities`),
how many times and for how long it may execute them (`execution.*`), the
risk tier it must not exceed (`risk.risk_level`), and whether high-impact
calls require a human to approve them first (`governance.hitl_required`).

Sibling to the Capability Contract (schema.py/contract.py): a Capability
Contract describes what a tool *can* do; a Behavior Contract constrains what
an agent *may* do with the tools available to it. Inspired by the "Agent
Behavior Contract" (ABC) layer in github.com/Data-with-rajan/UTCD — a real
gap ThinkingFabric didn't have a concept for at all.

Not everything a Behavior Contract can *declare* is actually *enforced* —
being explicit about that split matters as much as the enforcement itself
(same practice as signing.py's documented identity-vs-integrity limit):

  ENFORCED (by BehaviorSession / planner.plan's allowed_capability_ids gate):
    - tools.allowed_capabilities    — Planner only considers listed capability ids
    - execution.max_tool_calls      — session refuses the (n+1)th run() call
    - execution.timeout_seconds     — session refuses calls past its wall-clock budget
    - execution.allowed_permissions — forwarded into the existing Planner permission gate
    - risk.risk_level               — checked once at construction: every allowed
                                       capability's *implied* risk (from its declared
                                       `permissions`, see implied_risk_level) must not
                                       exceed the contract's declared ceiling
    - risk.require_sandbox          — checked once at construction: every allowed
                                       capability must declare `wraps.resource_limits`
                                       (sandbox.py's real memory/CPU-time enforcement) —
                                       see check_sandbox_requirement. Not full OS-level
                                       isolation (no network/filesystem containment; see
                                       SECURITY.md), which is why this stays its own,
                                       narrower check rather than folding into risk_level.
    - governance.hitl_required      — session refuses to execute unless given an
                                       `approve` callback that returns True for that call

  DECLARED ONLY, not enforced (no subsystem exists yet to check them against):
    - mission.*                     — descriptive context, not machine-checkable
    - risk.logging_required         — history.record_execution() always runs regardless;
                                       this field isn't read to conditionally enable it
    - ethics.*                      — intent can't be verified from a schema field
    - governance.memory_policy      — ThinkingFabric has no memory/state layer at all
    - governance.data_residency     — no Capability Contract field records where a
                                       wrapped server actually processes data
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Callable

import jsonschema
from rich.table import Table

from thinkingfabric import _yaml, history, planner, registry, runtime
from thinkingfabric.contract import contract_key

RISK_ORDER = {"low": 0, "medium": 1, "high": 2}

# Heuristic only (documented, not authoritative — see implied_risk_level):
# any permission touching direct filesystem/terminal/database/cloud/payment
# access is "high"; any other declared permission is "medium"; none is "low".
HIGH_RISK_PERMISSIONS = frozenset({"filesystem", "terminal", "database", "aws", "stripe"})


class BehaviorContractError(Exception):
    """Raised for Behavior Contract schema, resolution, or risk-parity
    failures. Carries every error found, not just the first."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


class BehaviorViolation(Exception):
    """Raised by a live BehaviorSession call that would violate an enforced
    constraint: budget exhausted, capability not allowed, missing HITL
    approval, or no allowed capability could be planned."""


@lru_cache(maxsize=1)
def load_schema() -> dict:
    raw = resources.files("thinkingfabric.schemas").joinpath("behavior.schema.json").read_text()
    return json.loads(raw)


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = load_schema()
    return jsonschema.validators.validator_for(schema)(schema)


def validate_schema(behavior_contract: dict) -> None:
    """Validate a Behavior Contract dict against the schema. Raises
    BehaviorContractError with every violation found."""
    errors = sorted(_validator().iter_errors(behavior_contract), key=lambda e: list(e.path))
    if errors:
        messages = []
        for e in errors:
            location = "/".join(str(p) for p in e.path) or "<root>"
            messages.append(f"{location}: {e.message}")
        raise BehaviorContractError(messages)


def load_behavior_contract_file(path: str | Path) -> dict:
    """Parse a .yaml/.yml/.json Behavior Contract file into a dict. Does not
    validate — call `validate_schema` or `load_and_validate` for that."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        data = _yaml.load(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unrecognized behavior contract file extension: {path.suffix} (expected .yaml/.yml/.json)")
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON/YAML object")
    return data


def implied_risk_level(capability_contract: dict) -> str:
    """Heuristic only: derives an implied risk tier from a Capability
    Contract's declared `permissions`, since the Capability Contract schema
    has no native risk_level field of its own. Any permission touching
    direct filesystem/terminal/database/cloud/payment access is "high"; any
    other declared permission (internet, github, slack, browser, email) is
    "medium"; no declared permissions is "low"."""
    permissions = set(capability_contract.get("permissions", []) or [])
    if permissions & HIGH_RISK_PERMISSIONS:
        return "high"
    if permissions:
        return "medium"
    return "low"


def resolve_allowed_capabilities(behavior_contract: dict, registry_dir: Path) -> list[dict]:
    """Every entry in tools.allowed_capabilities is a registry.search() query
    (same dot-hierarchy prefix semantics as `tf search`/`tf plan` — no
    separate wildcard syntax) resolved against the registry. Raises if an
    entry matches nothing published, since a Behavior Contract that allows a
    capability which doesn't exist can't be risk-checked."""
    resolved: list[dict] = []
    errors = []
    for query in behavior_contract["tools"]["allowed_capabilities"]:
        matches = registry.search(query, registry_dir)
        if not matches:
            errors.append(f"tools.allowed_capabilities entry '{query}' matches no published capability in {registry_dir}")
            continue
        resolved.extend(matches)
    if errors:
        raise BehaviorContractError(errors)
    return resolved


def check_risk_parity(behavior_contract: dict, resolved_capabilities: list[dict]) -> None:
    """Risk Inheritance: the contract's declared risk_level ceiling must be
    >= the implied risk of every capability it allows. A contract that only
    allows `time.convert` (permissions: []) can honestly declare risk_level:
    low; one that also allows `github.search.code` (permissions: [internet,
    github] -> implied "medium") cannot."""
    ceiling = RISK_ORDER[behavior_contract["risk"]["risk_level"]]
    violations = []
    for cap in resolved_capabilities:
        implied = implied_risk_level(cap)
        if RISK_ORDER[implied] > ceiling:
            violations.append(
                f"{contract_key(cap)} has implied risk '{implied}' (from permissions "
                f"{sorted(cap.get('permissions', []) or [])}), exceeding the contract's "
                f"declared risk_level '{behavior_contract['risk']['risk_level']}'"
            )
    if violations:
        raise BehaviorContractError(violations)


def check_sandbox_requirement(behavior_contract: dict, resolved_capabilities: list[dict]) -> None:
    """If risk.require_sandbox is true, every allowed capability must
    declare `wraps.resource_limits` — the real memory/CPU-time enforcement
    sandbox.py provides (see runtime.py's McpStdioAdapter). This is
    deliberately narrower than full OS-level sandboxing (no network or
    filesystem containment — see SECURITY.md's honest boundary), which is
    why it's checked separately from risk_level rather than folded into it:
    a contract could have a low implied risk (no declared permissions) and
    still be worth resource-limiting against a hung or memory-runaway
    process, independent of what network/filesystem access it declares."""
    if not behavior_contract.get("risk", {}).get("require_sandbox"):
        return
    violations = []
    for cap in resolved_capabilities:
        if not cap.get("wraps", {}).get("resource_limits"):
            violations.append(
                f"{contract_key(cap)} has no wraps.resource_limits declared, but this "
                "Behavior Contract's risk.require_sandbox is true"
            )
    if violations:
        raise BehaviorContractError(violations)


def _validate_all(behavior_contract: dict, registry_dir: Path) -> list[dict]:
    """Shared by load_and_validate() (file-based, used by the CLI for early
    failure with good error messages) and BehaviorSession.__post_init__
    (dict-based, for programmatic callers that build a contract in memory) —
    both need the same schema + resolution + risk-parity + sandbox checks."""
    validate_schema(behavior_contract)
    resolved = resolve_allowed_capabilities(behavior_contract, registry_dir)
    check_risk_parity(behavior_contract, resolved)
    check_sandbox_requirement(behavior_contract, resolved)
    return resolved


def load_and_validate(path: str | Path, registry_dir: Path = registry.DEFAULT_REGISTRY_DIR) -> dict:
    """Load a Behavior Contract file, validate its schema, resolve every
    tools.allowed_capabilities entry against the registry, and check risk
    parity. Raises BehaviorContractError on any failure."""
    behavior_contract = load_behavior_contract_file(path)
    _validate_all(behavior_contract, registry_dir)
    return behavior_contract


def render(behavior_contract: dict) -> Table:
    """Rich Table summary of a Behavior Contract — mirrors profile.render()'s
    Capability Profile card, but distinguishes ENFORCED fields from
    DECLARED-ONLY ones (see module docstring) rather than presenting every
    field as equally load-bearing."""
    execution = behavior_contract.get("execution", {}) or {}
    risk = behavior_contract.get("risk", {}) or {}
    governance = behavior_contract.get("governance", {}) or {}
    mission = behavior_contract.get("mission", {}) or {}
    ethics = behavior_contract.get("ethics", {}) or {}

    table = Table(
        title=f"Behavior Contract — {behavior_contract.get('contract_id')}@{behavior_contract.get('version')}",
        show_header=False,
    )
    table.add_column("field", style="bold")
    table.add_column("value")

    table.add_row("Description", behavior_contract.get("description", "—"))
    table.add_row("Mission (declared only)", mission.get("primary_goal", "—"))
    table.add_row("Allowed capabilities [enforced]", ", ".join(behavior_contract.get("tools", {}).get("allowed_capabilities", [])) or "—")
    table.add_row("Max tool calls [enforced]", str(execution.get("max_tool_calls", "—")))
    table.add_row("Timeout seconds [enforced]", str(execution.get("timeout_seconds", "—")))
    table.add_row("Allowed permissions [enforced]", ", ".join(execution.get("allowed_permissions", []) or []) or "none")
    table.add_row("Risk level [enforced: parity check]", risk.get("risk_level", "—"))
    table.add_row("Require sandbox [enforced: needs resource_limits]", str(risk.get("require_sandbox", "—")))
    table.add_row("Logging required (declared only)", str(risk.get("logging_required", "—")))
    table.add_row("HITL required [enforced]", str(governance.get("hitl_required", "—")))
    table.add_row("Memory policy (declared only)", governance.get("memory_policy", "—"))
    table.add_row("Data residency (declared only)", ", ".join(governance.get("data_residency", []) or []) or "—")
    table.add_row("Ethics (declared only)", ", ".join(k for k, v in ethics.items() if v) or "—")

    return table


@dataclass
class BehaviorSession:
    """Enforces a Behavior Contract's execution.* and governance.hitl_required
    constraints across (potentially many) calls, in-process.

    A "session" here is exactly one BehaviorSession instance's lifetime —
    each `.run()` call counts against max_tool_calls, and the wall-clock
    started at construction counts against timeout_seconds. There is no
    persistence across separate `tf` invocations; a caller that needs a
    multi-call budget enforced across multiple CLI runs must keep the Python
    object alive itself. `tf behavior run` wires up exactly one call per
    invocation — see ROADMAP.md for a longer-lived session command.
    """

    contract: dict
    registry_dir: Path = registry.DEFAULT_REGISTRY_DIR
    approve: Callable[[str, dict], bool] | None = None
    calls_made: int = field(default=0, init=False)
    _started_at: float = field(default_factory=time.monotonic, init=False)

    def __post_init__(self) -> None:
        resolved = _validate_all(self.contract, self.registry_dir)
        self._allowed_ids = frozenset(c["id"] for c in resolved)

    def _check_budget(self) -> None:
        execution = self.contract["execution"]
        if self.calls_made >= execution["max_tool_calls"]:
            raise BehaviorViolation(f"session has used its full max_tool_calls budget ({execution['max_tool_calls']})")
        elapsed = time.monotonic() - self._started_at
        if elapsed > execution["timeout_seconds"]:
            raise BehaviorViolation(
                f"session exceeded its timeout_seconds budget ({execution['timeout_seconds']}s, {elapsed:.1f}s elapsed)"
            )

    def plan(self, query: str) -> planner.ExecutionTrace:
        """Plan QUERY restricted to this contract's tools.allowed_capabilities
        and execution.allowed_permissions. Does not consume the
        max_tool_calls budget — only actual execution does, same as the
        CLI's `tf plan` vs `tf run` distinction."""
        allowed_permissions = frozenset(self.contract["execution"].get("allowed_permissions", []) or [])
        return planner.plan(
            query,
            self.registry_dir,
            allowed_permissions=allowed_permissions,
            allowed_capability_ids=self._allowed_ids,
        )

    def run(self, query: str, arguments: dict) -> runtime.ExecutionResult:
        """Plan QUERY within this session's constraints, then actually
        execute it — enforcing budget, HITL approval, and recording the
        outcome to execution history exactly like `tf run` does."""
        self._check_budget()
        trace = self.plan(query)
        if not trace.chosen:
            raise BehaviorViolation(f"no allowed capability could be planned for '{query}': {trace.reason}")

        if self.contract["governance"].get("hitl_required"):
            if self.approve is None or not self.approve(trace.chosen["id"], arguments):
                raise BehaviorViolation(
                    f"{trace.chosen['id']} requires human-in-the-loop approval "
                    "(governance.hitl_required) and none was given"
                )

        self.calls_made += 1
        result = runtime.execute(trace.chosen, arguments)
        history.record_execution(
            trace.chosen["id"],
            trace.chosen["version"],
            success=not result.is_error,
            latency_ms=result.latency_ms,
            registry_dir=self.registry_dir,
        )
        return result

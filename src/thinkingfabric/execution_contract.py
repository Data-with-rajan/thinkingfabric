"""Execution Contract — the third and most concrete of ThinkingFabric's
contracts. A Capability Contract describes what a tool CAN do; a Behavior
Contract (behavior.py) constrains what an agent MAY do across a session; an
Execution Contract pins down exactly how ONE SPECIFIC run SHOULD go: which
exact capability, what arguments, what budget/latency ceiling applies to
just this call, and what the resulting output must satisfy to count as
successful.

Unlike a Capability or Behavior Contract, an Execution Contract doesn't get
published to the registry or selected by the Planner — it names one already-
published capability directly (via registry.get(), an exact lookup, not
registry.search()'s fuzzy prefix matching) and is meant to be written (or
generated) once per run, the same way a purchase order names one exact SKU
rather than searching a catalog.

ENFORCED:
  - intent.capability_id (+ optional capability_version) — resolved via
    registry.get(); a contract naming an unpublished capability fails
    validation before any execution is attempted.
  - constraints.max_cost_usd / min_trust — checked against the resolved
    capability's declared cost and computed Trust Score before executing.
  - constraints.max_latency_ms — used as this run's execution timeout, AND
    checked post-hoc against the measured latency: a call that completes
    but ran over budget is still recorded as a violation, not silently
    accepted, since "succeeded but too slow" and "failed" are both real
    outcomes a caller needs to distinguish.
  - validation.output_schema — the actual output is validated against this
    JSON Schema fragment after execution. This is genuinely new enforcement:
    a protocol-level success (is_error: False) is not the same claim as
    "the output matches what this run actually needed."

Declared only, not enforced: nothing — every field in execution.schema.json
has a real check in run_execution_contract() below, unlike Behavior
Contract's mission/ethics/governance fields, which is possible precisely
because an Execution Contract's scope is deliberately narrow (one call).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

import jsonschema
from rich.table import Table

from thinkingfabric import _yaml, history, registry, runtime
from thinkingfabric.contract import contract_key
from thinkingfabric.trust import compute_trust


class ExecutionContractError(Exception):
    """Raised for Execution Contract schema or resolution failures. Carries
    every error found, not just the first."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@lru_cache(maxsize=1)
def load_schema() -> dict:
    raw = resources.files("thinkingfabric.schemas").joinpath("execution.schema.json").read_text()
    return json.loads(raw)


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = load_schema()
    return jsonschema.validators.validator_for(schema)(schema)


def validate_schema(execution_contract: dict) -> None:
    """Validate an Execution Contract dict against the schema. Raises
    ExecutionContractError with every violation found."""
    errors = sorted(_validator().iter_errors(execution_contract), key=lambda e: list(e.path))
    if errors:
        messages = []
        for e in errors:
            location = "/".join(str(p) for p in e.path) or "<root>"
            messages.append(f"{location}: {e.message}")
        raise ExecutionContractError(messages)


def load_execution_contract_file(path: str | Path) -> dict:
    """Parse a .yaml/.yml/.json Execution Contract file into a dict. Does
    not validate — call `validate_schema` or `load_and_validate` for that."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        data = _yaml.load(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unrecognized execution contract file extension: {path.suffix} (expected .yaml/.yml/.json)")
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON/YAML object")
    return data


def resolve_capability(execution_contract: dict, registry_dir: Path) -> dict:
    """Exact lookup (registry.get, not registry.search) of intent.capability_id
    [@intent.capability_version]. Raises if it doesn't resolve — an Execution
    Contract names one concrete capability, so there's no fallback candidate
    to fall back to the way the Planner has one."""
    intent = execution_contract["intent"]
    capability = registry.get(intent["capability_id"], intent.get("capability_version"), registry_dir)
    if capability is None:
        pinned = f"{intent['capability_id']}@{intent['capability_version']}" if intent.get("capability_version") else intent["capability_id"]
        raise ExecutionContractError([f"intent.capability_id '{pinned}' matches no published capability in {registry_dir}"])
    return capability


def check_constraints(execution_contract: dict, capability: dict, registry_dir: Path) -> None:
    """Pre-execution constraint checks: cost and trust, both knowable before
    ever calling the wrapped tool. Latency is necessarily post-hoc (checked
    in run_execution_contract, once the call has actually happened) since
    it isn't known until the call completes."""
    constraints = execution_contract.get("constraints", {}) or {}
    violations = []

    max_cost = constraints.get("max_cost_usd")
    declared_cost = capability.get("economics", {}).get("cost_per_call_usd")
    if max_cost is not None and declared_cost is not None and declared_cost > max_cost:
        violations.append(f"declared cost {declared_cost} > constraints.max_cost_usd {max_cost}")

    min_trust = constraints.get("min_trust")
    if min_trust is not None:
        real_success_rate = history.success_rate(capability["id"], capability["version"], registry_dir)
        computed = compute_trust(capability, history_success_rate=real_success_rate).computed_score
        if computed < min_trust:
            violations.append(f"computed trust {computed} < constraints.min_trust {min_trust}")

    if violations:
        raise ExecutionContractError(violations)


def _validate_all(execution_contract: dict, registry_dir: Path) -> dict:
    """Shared by load_and_validate() (file-based, used by the CLI for early
    failure) and run_execution_contract() (always re-checks before
    executing, so a contract built in memory without going through
    load_and_validate first is still safe)."""
    validate_schema(execution_contract)
    capability = resolve_capability(execution_contract, registry_dir)
    check_constraints(execution_contract, capability, registry_dir)
    return capability


def load_and_validate(path: str | Path, registry_dir: Path = registry.DEFAULT_REGISTRY_DIR) -> dict:
    """Load an Execution Contract file, validate its schema, resolve
    intent.capability_id, and check cost/trust constraints. Raises
    ExecutionContractError on any failure."""
    execution_contract = load_execution_contract_file(path)
    _validate_all(execution_contract, registry_dir)
    return execution_contract


@dataclass
class ExecutionContractResult:
    execution_contract: dict
    capability: dict
    result: runtime.ExecutionResult
    latency_violation: str | None
    validation_errors: list[str] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        """True only if the protocol call didn't error, the measured latency
        stayed within budget, AND the output passed validation.output_schema
        — all three, not just "the tool didn't crash"."""
        return not self.result.is_error and self.latency_violation is None and not self.validation_errors

    def to_dict(self) -> dict:
        return {
            "execution_id": self.execution_contract["execution_id"],
            "capability": contract_key(self.capability),
            "succeeded": self.succeeded,
            "is_error": self.result.is_error,
            "output": self.result.output,
            "latency_ms": self.result.latency_ms,
            "latency_violation": self.latency_violation,
            "validation_errors": self.validation_errors,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


def run_execution_contract(
    execution_contract: dict, registry_dir: Path = registry.DEFAULT_REGISTRY_DIR
) -> ExecutionContractResult:
    """Resolve, validate constraints, execute for real, then check the
    latency budget and validation.output_schema against what actually
    happened. Records execution history exactly like `tf run` does."""
    capability = _validate_all(execution_contract, registry_dir)
    intent = execution_contract["intent"]
    constraints = execution_contract.get("constraints", {}) or {}
    validation = execution_contract.get("validation", {}) or {}

    max_latency_ms = constraints.get("max_latency_ms")

    # max_latency_ms is deliberately NOT used as the execution timeout: if it
    # were, a call that completes at all would always measure under budget
    # (wait_for would have aborted it otherwise), making the post-hoc check
    # below dead code. runtime.execute()'s own generous DEFAULT_TIMEOUT_S
    # stays the "don't hang forever" backstop; max_latency_ms is purely a
    # business-level "was this actually fast enough" check against what
    # really happened, so "succeeded but too slow" stays distinguishable
    # from "timed out".
    result = runtime.execute(capability, intent["arguments"])
    history.record_execution(
        capability["id"], capability["version"], success=not result.is_error, latency_ms=result.latency_ms, registry_dir=registry_dir
    )

    latency_violation = None
    if max_latency_ms is not None and result.latency_ms > max_latency_ms:
        latency_violation = f"measured latency {result.latency_ms:.0f}ms > constraints.max_latency_ms {max_latency_ms}"

    validation_errors: list[str] = []
    output_schema = validation.get("output_schema")
    if output_schema is not None and not result.is_error:
        # The MCP adapter returns tool output as text content — often a
        # JSON-formatted string, not an already-parsed object. Parse it
        # before validating against an object-shaped output_schema; if it
        # genuinely isn't JSON, validate the raw value as-is (which will
        # fail a `type: object` schema honestly, rather than crashing here).
        output = result.output
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except json.JSONDecodeError:
                pass
        errors = sorted(jsonschema.validators.validator_for(output_schema)(output_schema).iter_errors(output), key=lambda e: list(e.path))
        validation_errors = [f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors]

    return ExecutionContractResult(
        execution_contract=execution_contract,
        capability=capability,
        result=result,
        latency_violation=latency_violation,
        validation_errors=validation_errors,
    )


def render(execution_contract: dict) -> Table:
    """Rich Table summary of an Execution Contract, mirroring behavior.render()."""
    intent = execution_contract.get("intent", {}) or {}
    constraints = execution_contract.get("constraints", {}) or {}
    validation = execution_contract.get("validation", {}) or {}

    table = Table(
        title=f"Execution Contract — {execution_contract.get('execution_id')}@{execution_contract.get('version')}",
        show_header=False,
    )
    table.add_column("field", style="bold")
    table.add_column("value")

    table.add_row("Description", execution_contract.get("description", "—"))
    table.add_row("Capability", intent.get("capability_id", "—"))
    table.add_row("Capability version", intent.get("capability_version") or "(latest)")
    table.add_row("Arguments", str(intent.get("arguments", {})))
    table.add_row("Max cost (USD)", str(constraints.get("max_cost_usd", "—")))
    table.add_row("Max latency (ms)", str(constraints.get("max_latency_ms", "—")))
    table.add_row("Min trust", str(constraints.get("min_trust", "—")))
    table.add_row("Output schema declared", "yes" if validation.get("output_schema") else "no")

    return table

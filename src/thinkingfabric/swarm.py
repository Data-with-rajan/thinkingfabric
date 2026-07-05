"""Swarm Contract — coordinates multiple named agent sessions (each its own
`behavior.BehaviorSession`, governed by its own Behavior Contract) into a
declared, ordered pipeline, threading one step's real execution output into
a later step's input arguments.

Scope, stated honestly: this is FIXED, DECLARED pipeline orchestration, not
autonomous multi-agent negotiation, dynamic task decomposition, or
agent-to-agent decision-making. Every step's agent, capability, and argument
wiring is written down in the Swarm Contract file ahead of time — nothing
here decides *what* to do at runtime, only executes a predetermined
sequence for real, with real data flowing between steps. Building a system
where agents decide their own next steps would need an LLM (or other
reasoning engine) driving the Planner, which is a different, larger thing
entirely (see WHITEPAPER.md's long-term "Cognitive Engine" vision, and the
prompt-injection caveat SECURITY.md already names for that).

Each named agent's own Behavior Contract still enforces everything it
already enforces on its own — allowed_capabilities, call/timeout budget,
permissions, risk parity, HITL approval — a Swarm Contract adds pipeline
sequencing and output-to-input data flow on top, it doesn't relax or
bypass any of that per-agent governance.

Placeholder resolution (`{{step_name.field.path}}`) is intentionally
simple: exact-match string substitution with a dotted-path lookup into the
referenced step's (JSON-parsed, if it's a JSON string) output — not a
general expression language. A step referencing another step that hasn't
run yet, doesn't exist, or whose output doesn't have the named field, is a
real SwarmExecutionError, not a silently-skipped no-op.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Callable

import jsonschema
from rich.table import Table

from thinkingfabric import behavior
from thinkingfabric.registry import DEFAULT_REGISTRY_DIR
from thinkingfabric.runtime import ExecutionResult

_PLACEHOLDER_RE = re.compile(r"^\{\{\s*([^}]+?)\s*\}\}$")


class SwarmContractError(Exception):
    """Raised for Swarm Contract schema or resolution failures. Carries
    every error found, not just the first."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


class SwarmExecutionError(Exception):
    """Raised when a pipeline step can't actually run: an unknown agent
    reference, a placeholder referencing a step that hasn't executed yet
    or doesn't exist, or a field path that doesn't resolve to a value."""


@lru_cache(maxsize=1)
def load_schema() -> dict:
    raw = resources.files("thinkingfabric.schemas").joinpath("swarm.schema.json").read_text()
    return json.loads(raw)


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = load_schema()
    return jsonschema.validators.validator_for(schema)(schema)


def validate_schema(swarm_contract: dict) -> None:
    """Validate a Swarm Contract dict against the schema. Raises
    SwarmContractError with every violation found."""
    errors = sorted(_validator().iter_errors(swarm_contract), key=lambda e: list(e.path))
    if errors:
        messages = []
        for e in errors:
            location = "/".join(str(p) for p in e.path) or "<root>"
            messages.append(f"{location}: {e.message}")
        raise SwarmContractError(messages)


def load_swarm_contract_file(path: str | Path) -> dict:
    """Parse a .yaml/.yml/.json Swarm Contract file into a dict. Does not
    validate — call `validate_schema` or `load_and_validate` for that."""
    from thinkingfabric import _yaml

    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        data = _yaml.load(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unrecognized swarm contract file extension: {path.suffix} (expected .yaml/.yml/.json)")
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON/YAML object")
    return data


def load_and_validate(path: str | Path) -> dict:
    """Load a Swarm Contract file and validate its schema. Raises
    SwarmContractError on failure. Doesn't resolve agents' Behavior
    Contracts yet — that happens per-agent in SwarmSession, since it needs
    a registry_dir to check each one against."""
    swarm_contract = load_swarm_contract_file(path)
    validate_schema(swarm_contract)
    return swarm_contract


def _resolve_field_path(output: object, dotted_path: str) -> object | None:
    """Dotted-path lookup into a step's output, parsing it as JSON first if
    it's a string (matching execution_contract.py's established pattern for
    the same reason: MCP adapters return JSON-formatted text, not
    already-parsed objects). Returns None if any segment doesn't resolve —
    the caller turns that into a real error, not a silent None."""
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except json.JSONDecodeError:
            pass
    current = output
    for part in dotted_path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _resolve_arguments(arguments: dict, step_results: dict[str, ExecutionResult]) -> dict:
    """Replace any argument value that is EXACTLY '{{step_name.field.path}}'
    with the real value from a previously-executed step's output. Values
    that aren't an exact placeholder match (including strings that merely
    contain '{{...}}' as part of a longer string) pass through unchanged —
    this is intentionally not a templating engine, just a reference
    mechanism for whole-value handoff between steps."""
    resolved = {}
    for key, value in arguments.items():
        match = _PLACEHOLDER_RE.match(value) if isinstance(value, str) else None
        if match is None:
            resolved[key] = value
            continue
        ref = match.group(1)
        step_name, _, field_path = ref.partition(".")
        if step_name not in step_results:
            raise SwarmExecutionError(
                f"argument '{key}' references step '{step_name}', which hasn't executed yet or doesn't exist "
                f"(executed so far: {sorted(step_results)})"
            )
        resolved_value = _resolve_field_path(step_results[step_name].output, field_path) if field_path else step_results[step_name].output
        if resolved_value is None:
            raise SwarmExecutionError(f"argument '{key}' references '{{{{{ref}}}}}', which does not resolve to a value")
        resolved[key] = resolved_value
    return resolved


@dataclass
class SwarmStepResult:
    step: str
    agent: str
    capability_id: str
    result: ExecutionResult


@dataclass
class SwarmSession:
    """Constructs one `BehaviorSession` per agent declared in the Swarm
    Contract, then runs the declared pipeline in order, threading each
    step's real output into later steps' arguments via `_resolve_arguments`.

    `base_dir` is where `agents.*.behavior_contract` relative paths resolve
    from — use `from_file()` to get this right automatically from a Swarm
    Contract file's own location, rather than the caller's CWD.
    """

    swarm_contract: dict
    registry_dir: Path = DEFAULT_REGISTRY_DIR
    base_dir: Path = field(default_factory=Path.cwd)
    approve: Callable[[str, dict], bool] | None = None
    _sessions: dict[str, behavior.BehaviorSession] = field(default_factory=dict, init=False)
    _step_results: dict[str, ExecutionResult] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        validate_schema(self.swarm_contract)
        for agent_name, agent_spec in self.swarm_contract["agents"].items():
            behavior_path = self.base_dir / agent_spec["behavior_contract"]
            behavior_contract = behavior.load_and_validate(behavior_path, self.registry_dir)
            self._sessions[agent_name] = behavior.BehaviorSession(
                behavior_contract, registry_dir=self.registry_dir, base_dir=behavior_path.parent, approve=self.approve
            )

    def run_pipeline(self) -> list[SwarmStepResult]:
        """Run every declared step in order, real execution each time (no
        dry-run mode) — a step that fails still lets the exception surface
        immediately, same as a single BehaviorSession.run() would, rather
        than silently continuing the pipeline with a failed step's output."""
        step_results: list[SwarmStepResult] = []
        for step_spec in self.swarm_contract["pipeline"]:
            step_name = step_spec["step"]
            agent_name = step_spec["agent"]
            if agent_name not in self._sessions:
                raise SwarmExecutionError(
                    f"pipeline step '{step_name}' references unknown agent '{agent_name}' "
                    f"(declared agents: {sorted(self._sessions)})"
                )
            arguments = _resolve_arguments(step_spec.get("arguments", {}) or {}, self._step_results)
            result = self._sessions[agent_name].run(step_spec["capability"], arguments)
            self._step_results[step_name] = result
            step_results.append(SwarmStepResult(step=step_name, agent=agent_name, capability_id=step_spec["capability"], result=result))
        return step_results


def session_from_file(
    path: str | Path,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    approve: Callable[[str, dict], bool] | None = None,
) -> SwarmSession:
    """Load, validate, and construct a SwarmSession from a Swarm Contract
    file — sets base_dir to the file's own directory so agents.*.behavior_contract
    relative paths resolve correctly regardless of the caller's CWD."""
    path = Path(path)
    swarm_contract = load_and_validate(path)
    return SwarmSession(swarm_contract, registry_dir=registry_dir, base_dir=path.parent, approve=approve)


def render(swarm_contract: dict) -> Table:
    """Rich Table summary of a Swarm Contract, mirroring behavior.render()/execution_contract.render()."""
    table = Table(
        title=f"Swarm Contract — {swarm_contract.get('swarm_id')}@{swarm_contract.get('version')}",
        show_header=False,
    )
    table.add_column("field", style="bold")
    table.add_column("value")

    table.add_row("Description", swarm_contract.get("description", "—"))
    table.add_row("Agents", ", ".join(f"{name} -> {spec['behavior_contract']}" for name, spec in swarm_contract.get("agents", {}).items()))
    for step_spec in swarm_contract.get("pipeline", []):
        args = step_spec.get("arguments", {}) or {}
        table.add_row(
            f"Step: {step_spec['step']}",
            f"{step_spec['agent']} runs {step_spec['capability']} with {args}",
        )

    return table

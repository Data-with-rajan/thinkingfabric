"""Eval Suite — real evaluation engineering applied to the Trust Framework.

A Capability Contract's `quality.benchmarks` field (`[{name, score, n}]`) has
existed in the schema since Phase 1 and is a real, weighted (25%) input to
the computed Trust Score (see `trust.py`) — but until this module, nothing
ever generated it from an actual measurement. A publisher could write any
`score` they liked, and the Trust Score would trust it exactly as much as a
genuinely measured one. `tf eval run --update-contract` closes that gap: it
writes the real, measured pass rate from an actual eval run into
`quality.benchmarks`, so that 25% component becomes evidence rather than a
number someone typed in.

Two kinds of eval suite:

  `kind: capability` — runs each case's `arguments` against a target
  capability for real (`runtime.execute`) and checks the real output against
  `expect_output_schema`. Measures that capability's own correctness.
  `--update-contract` writes the resulting pass rate into that capability's
  own `quality.benchmarks`.

  `kind: ask` — runs each case's `query` through `tf ask`'s real LLM router
  (`llm_planner.translate_query`) and checks the chosen `capability_id`/
  `arguments` against `expect_capability_id`/`expect_arguments`. Measures
  the router's accuracy across the whole registry, not any one capability's
  quality — there is no natural single contract to write a score back into,
  so `--update-contract` only applies to `kind: capability`.

Both kinds produce the same `EvalReport` shape: a real, inspectable
pass/fail per case plus an overall pass rate, the same "explainable, not a
guess" standard `planner.ExecutionTrace` already holds itself to.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

import jsonschema

from thinkingfabric import _yaml, registry, runtime
from thinkingfabric.contract import load_and_validate as load_capability_and_validate
from thinkingfabric.registry import LocalFileRegistry, RegistryBackend


class EvalSuiteError(Exception):
    """Raised for Eval Suite schema or resolution failures. Carries every
    error found, not just the first."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@lru_cache(maxsize=1)
def load_schema() -> dict:
    raw = resources.files("thinkingfabric.schemas").joinpath("eval.schema.json").read_text()
    return json.loads(raw)


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = load_schema()
    return jsonschema.validators.validator_for(schema)(schema)


def validate_schema(eval_suite: dict) -> None:
    """Validate an Eval Suite dict against the schema. Raises EvalSuiteError
    with every violation found."""
    errors = sorted(_validator().iter_errors(eval_suite), key=lambda e: list(e.path))
    if errors:
        messages = []
        for e in errors:
            location = "/".join(str(p) for p in e.path) or "<root>"
            messages.append(f"{location}: {e.message}")
        raise EvalSuiteError(messages)


def load_eval_suite_file(path: str | Path) -> dict:
    """Parse a .yaml/.yml/.json Eval Suite file into a dict. Does not
    validate — call `validate_schema` or `load_and_validate` for that."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        data = _yaml.load(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unrecognized eval suite file extension: {path.suffix} (expected .yaml/.yml/.json)")
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON/YAML object")
    return data


def load_and_validate(path: str | Path) -> dict:
    """Load an Eval Suite file and validate its schema. Raises
    EvalSuiteError on failure."""
    eval_suite = load_eval_suite_file(path)
    validate_schema(eval_suite)
    return eval_suite


@dataclass
class EvalCaseResult:
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


@dataclass
class EvalReport:
    eval_id: str
    version: str
    kind: str
    case_results: list[EvalCaseResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.case_results)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.case_results if c.passed)

    @property
    def pass_rate(self) -> float:
        """0.0-1.0, matching quality.benchmarks[].score's expected range in
        trust.py's compute_trust (which clamps to [0, 1]) — not a 0-100
        percentage."""
        return self.passed / self.total if self.total else 0.0

    def to_dict(self) -> dict:
        return {
            "eval_id": self.eval_id,
            "version": self.version,
            "kind": self.kind,
            "total": self.total,
            "passed": self.passed,
            "pass_rate": round(self.pass_rate, 4),
            "cases": [c.to_dict() for c in self.case_results],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


def _parse_output(output: object) -> object:
    """MCP text-content output is often a JSON-formatted string, not an
    already-parsed object — same parsing step execution_contract.py already
    applies before validating against an object-shaped schema."""
    if isinstance(output, str):
        try:
            return json.loads(output)
        except json.JSONDecodeError:
            return output
    return output


def run_capability_eval(
    eval_suite: dict, registry_dir: Path = registry.DEFAULT_REGISTRY_DIR, registry_backend: RegistryBackend | None = None
) -> EvalReport:
    """kind: capability — execute each case's arguments for real against
    target.capability_id and check the real output against
    expect_output_schema. `registry_backend` defaults to a
    `LocalFileRegistry` built from `registry_dir` — pass a
    `registry_remote.RemoteRegistry` instead to evaluate a capability
    published on a real HTTP registry server."""
    backend = registry_backend or LocalFileRegistry(registry_dir)
    target_id = eval_suite.get("target", {}).get("capability_id")
    if not target_id:
        raise EvalSuiteError(["kind: capability requires target.capability_id"])

    capability = backend.get(target_id, None)
    if capability is None:
        raise EvalSuiteError([f"target.capability_id '{target_id}' matches no published capability"])

    case_results: list[EvalCaseResult] = []
    for case in eval_suite["cases"]:
        name = case["name"]
        arguments = case.get("arguments", {}) or {}
        result = runtime.execute(capability, arguments)
        if result.is_error:
            case_results.append(EvalCaseResult(name, False, f"execution failed: {result.output}"))
            continue

        expect_schema = case.get("expect_output_schema")
        if expect_schema:
            output = _parse_output(result.output)
            errors = sorted(jsonschema.validators.validator_for(expect_schema)(expect_schema).iter_errors(output), key=lambda e: list(e.path))
            if errors:
                messages = "; ".join(f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors)
                case_results.append(EvalCaseResult(name, False, f"output schema mismatch: {messages}"))
                continue

        case_results.append(EvalCaseResult(name, True, f"ok ({result.latency_ms:.0f}ms)"))

    return EvalReport(eval_suite["eval_id"], eval_suite["version"], "capability", case_results)


def run_ask_eval(eval_suite: dict, contracts: list[dict], provider) -> EvalReport:
    """kind: ask — route each case's query through the real LLM router
    (llm_planner.translate_query) and check the chosen capability_id/
    arguments against expect_capability_id/expect_arguments. Imports
    llm_planner lazily so `tf eval validate`/capability evals never need
    the network-facing module loaded."""
    from thinkingfabric import llm_planner

    case_results: list[EvalCaseResult] = []
    for case in eval_suite["cases"]:
        name = case["name"]
        query = case["query"]
        expect_id = case.get("expect_capability_id")

        try:
            plan = llm_planner.translate_query(query, contracts, provider)
        except llm_planner.LlmRoutingError as e:
            case_results.append(EvalCaseResult(name, expect_id is None, f"router error: {e}"))
            continue

        if plan.capability_id != expect_id:
            case_results.append(EvalCaseResult(name, False, f"expected capability_id {expect_id!r}, got {plan.capability_id!r}"))
            continue

        expect_arguments = case.get("expect_arguments") or {}
        mismatches = {k: (v, plan.arguments.get(k)) for k, v in expect_arguments.items() if plan.arguments.get(k) != v}
        if mismatches:
            case_results.append(EvalCaseResult(name, False, f"argument mismatch: {mismatches}"))
            continue

        case_results.append(EvalCaseResult(name, True, f"chose {plan.capability_id!r} with {plan.arguments}"))

    return EvalReport(eval_suite["eval_id"], eval_suite["version"], "ask", case_results)


def update_quality_benchmarks(contract_path: str | Path, report: EvalReport) -> dict:
    """Write `report`'s real measured pass rate into a Capability Contract's
    `quality.benchmarks`, keyed by eval_id — replacing any prior entry for
    the same eval_id (re-running an eval suite updates its own score, it
    doesn't accumulate stale duplicates). Only meaningful for a `kind:
    capability` report, since that's the only kind tied to one specific
    capability's own quality; the CLI enforces that restriction, this
    function just writes whatever report it's given.

    Returns the updated contract dict — the caller is responsible for
    writing it back to `contract_path` (same separation load_and_validate/
    the CLI already uses elsewhere: this module computes, the CLI persists)."""
    contract = load_capability_and_validate(contract_path)
    quality = contract.setdefault("quality", {})
    benchmarks = [b for b in (quality.get("benchmarks") or []) if b.get("name") != report.eval_id]
    benchmarks.append({"name": report.eval_id, "score": round(report.pass_rate, 4), "n": report.total})
    quality["benchmarks"] = benchmarks
    contract["quality"] = quality
    return contract

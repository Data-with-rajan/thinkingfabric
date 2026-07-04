import json
from pathlib import Path

import pytest
import yaml

from thinkingfabric import execution_contract
from thinkingfabric.contract import contract_key

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_bundled_schema_matches_spec_source_of_truth():
    spec_path = REPO_ROOT / "SPEC" / "execution.schema.json"
    assert json.loads(spec_path.read_text()) == execution_contract.load_schema()


def test_valid_execution_contract_passes_schema(time_convert_run_execution_path):
    contract = yaml.safe_load(time_convert_run_execution_path.read_text())
    execution_contract.validate_schema(contract)  # should not raise


def test_missing_required_fields_rejected():
    with pytest.raises(execution_contract.ExecutionContractError) as exc_info:
        execution_contract.validate_schema({"execution_id": "x.y", "version": "1.0.0"})
    assert "intent" in "\n".join(exc_info.value.errors)


def test_resolve_capability_raises_for_unpublished_id(registry_dir):
    contract = {"intent": {"capability_id": "nothing.published", "arguments": {}}}
    with pytest.raises(execution_contract.ExecutionContractError) as exc_info:
        execution_contract.resolve_capability(contract, registry_dir)
    assert "nothing.published" in exc_info.value.errors[0]


def test_resolve_capability_finds_exact_published_id(populated_registry):
    contract = {"intent": {"capability_id": "time.convert", "arguments": {}}}
    resolved = execution_contract.resolve_capability(contract, populated_registry)
    assert contract_key(resolved) == "time.convert@1.0.0"


def test_check_constraints_passes_when_within_budget(populated_registry):
    contract = {"constraints": {"max_cost_usd": 1.0, "min_trust": 1}}
    capability = execution_contract.resolve_capability({"intent": {"capability_id": "time.convert", "arguments": {}}}, populated_registry)
    execution_contract.check_constraints(contract, capability, populated_registry)  # should not raise


def test_check_constraints_rejects_cost_over_budget(populated_registry):
    """time.convert declares cost_per_call_usd: 0.0, so any positive
    max_cost_usd trivially passes — use github.search.code (0.002) instead,
    pinned against an unreasonably tight budget."""
    contract = {"constraints": {"max_cost_usd": 0.0001}}
    capability = execution_contract.resolve_capability({"intent": {"capability_id": "github.search.code", "arguments": {}}}, populated_registry)
    with pytest.raises(execution_contract.ExecutionContractError) as exc_info:
        execution_contract.check_constraints(contract, capability, populated_registry)
    assert "max_cost_usd" in exc_info.value.errors[0]


def test_check_constraints_rejects_trust_below_minimum(populated_registry):
    """github-search-code.capability.yaml declares trust.score: 45 and no
    security_review/publisher_verified/benchmarks that would push the
    computed score up — an unreachably high min_trust must be rejected."""
    contract = {"constraints": {"min_trust": 999}}
    capability = execution_contract.resolve_capability({"intent": {"capability_id": "github.search.code", "arguments": {}}}, populated_registry)
    with pytest.raises(execution_contract.ExecutionContractError) as exc_info:
        execution_contract.check_constraints(contract, capability, populated_registry)
    assert "min_trust" in exc_info.value.errors[0]


def test_load_and_validate_end_to_end(time_convert_run_execution_path, populated_registry):
    contract = execution_contract.load_and_validate(time_convert_run_execution_path, populated_registry)
    assert contract["execution_id"] == "run.morning-briefing-time-check.v1"


# --- run_execution_contract: real execution, no mocks ---


def test_run_execution_contract_succeeds_for_real(time_convert_run_execution_path, populated_registry):
    contract = yaml.safe_load(time_convert_run_execution_path.read_text())
    outcome = execution_contract.run_execution_contract(contract, populated_registry)
    assert outcome.succeeded
    assert not outcome.result.is_error
    assert outcome.latency_violation is None
    assert outcome.validation_errors == []


def test_run_execution_contract_fails_validation_when_output_schema_not_satisfied(populated_registry):
    contract = {
        "execution_id": "run.bad.v1",
        "version": "1.0.0",
        "intent": {
            "capability_id": "time.convert",
            "arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"},
        },
        "validation": {"output_schema": {"type": "object", "required": ["this_field_will_never_exist"]}},
    }
    outcome = execution_contract.run_execution_contract(contract, populated_registry)
    assert not outcome.succeeded
    assert not outcome.result.is_error  # the real call succeeded...
    assert outcome.validation_errors  # ...but didn't meet this run's own bar


def test_run_execution_contract_flags_latency_violation_without_failing_the_call(populated_registry):
    """An unreasonably tight max_latency_ms (below what time.convert ever
    actually takes) must be recorded as a violation without the underlying
    call itself being forced to fail — "succeeded but too slow" is a
    distinct, real outcome from "errored"."""
    contract = {
        "execution_id": "run.tight-budget.v1",
        "version": "1.0.0",
        "intent": {
            "capability_id": "time.convert",
            "arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"},
        },
        "constraints": {"max_latency_ms": 1},
    }
    outcome = execution_contract.run_execution_contract(contract, populated_registry)
    assert not outcome.succeeded
    assert outcome.latency_violation is not None
    assert "1ms" in outcome.latency_violation or "max_latency_ms 1" in outcome.latency_violation


def test_run_execution_contract_rejects_before_executing_when_cost_exceeds_budget(populated_registry):
    contract = {
        "execution_id": "run.too-expensive.v1",
        "version": "1.0.0",
        "intent": {"capability_id": "github.search.code", "arguments": {"q": "test"}},
        "constraints": {"max_cost_usd": 0.0001},
    }
    with pytest.raises(execution_contract.ExecutionContractError):
        execution_contract.run_execution_contract(contract, populated_registry)


def test_execution_contract_result_to_dict_roundtrip(time_convert_run_execution_path, populated_registry):
    contract = yaml.safe_load(time_convert_run_execution_path.read_text())
    outcome = execution_contract.run_execution_contract(contract, populated_registry)
    data = json.loads(outcome.to_json())
    assert data["execution_id"] == "run.morning-briefing-time-check.v1"
    assert data["succeeded"] is True

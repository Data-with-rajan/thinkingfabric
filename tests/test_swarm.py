import json
from pathlib import Path

import pytest
import yaml

from thinkingfabric import swarm
from thinkingfabric.runtime import ExecutionResult

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "EXAMPLES"


def test_bundled_schema_matches_spec_source_of_truth():
    spec_path = REPO_ROOT / "SPEC" / "swarm.schema.json"
    assert json.loads(spec_path.read_text()) == swarm.load_schema()


def test_valid_swarm_contract_passes_schema(time_relay_swarm_path):
    contract = yaml.safe_load(time_relay_swarm_path.read_text())
    swarm.validate_schema(contract)  # should not raise


def test_missing_required_fields_rejected():
    with pytest.raises(swarm.SwarmContractError) as exc_info:
        swarm.validate_schema({"swarm_id": "x.y", "version": "1.0.0"})
    errors = "\n".join(exc_info.value.errors)
    assert "agents" in errors
    assert "pipeline" in errors


# --- placeholder resolution, unit-level ---


def _fake_result(output) -> ExecutionResult:
    return ExecutionResult(capability_id="x", tool_name="x", arguments={}, output=output, latency_ms=1.0)


def test_resolve_field_path_into_dict():
    assert swarm._resolve_field_path({"target": {"timezone": "Asia/Kolkata"}}, "target.timezone") == "Asia/Kolkata"


def test_resolve_field_path_into_json_string():
    assert swarm._resolve_field_path(json.dumps({"a": {"b": 42}}), "a.b") == 42


def test_resolve_field_path_missing_segment_returns_none():
    assert swarm._resolve_field_path({"a": {}}, "a.b.c") is None


def test_resolve_arguments_substitutes_real_step_output():
    step_results = {"step1": _fake_result({"target": {"timezone": "Asia/Kolkata"}})}
    resolved = swarm._resolve_arguments({"source_timezone": "{{step1.target.timezone}}", "time": "09:00"}, step_results)
    assert resolved == {"source_timezone": "Asia/Kolkata", "time": "09:00"}


def test_resolve_arguments_passes_through_non_placeholder_strings():
    resolved = swarm._resolve_arguments({"time": "09:00", "note": "this has {{braces}} but isn't a full match plus text"}, {})
    assert resolved["time"] == "09:00"
    assert "braces" in resolved["note"]


def test_resolve_arguments_raises_for_unknown_step():
    with pytest.raises(swarm.SwarmExecutionError, match="step2"):
        swarm._resolve_arguments({"x": "{{step2.field}}"}, {"step1": _fake_result({})})


def test_resolve_arguments_raises_for_unresolvable_field():
    step_results = {"step1": _fake_result({"a": 1})}
    with pytest.raises(swarm.SwarmExecutionError, match="does not resolve"):
        swarm._resolve_arguments({"x": "{{step1.nonexistent}}"}, step_results)


def test_resolve_arguments_whole_output_reference_without_field_path():
    step_results = {"step1": _fake_result("plain text output")}
    resolved = swarm._resolve_arguments({"x": "{{step1}}"}, step_results)
    assert resolved["x"] == "plain text output"


# --- real end-to-end: two real agent sessions, real output-to-input handoff ---


def test_swarm_session_from_file_runs_real_two_step_pipeline(time_relay_swarm_path, populated_registry):
    session = swarm.session_from_file(time_relay_swarm_path, registry_dir=populated_registry)
    step_results = session.run_pipeline()

    assert len(step_results) == 2
    to_kolkata, relay_back = step_results
    assert to_kolkata.step == "to_kolkata"
    assert not to_kolkata.result.is_error
    kolkata_output = json.loads(to_kolkata.result.output)
    assert kolkata_output["target"]["timezone"] == "Asia/Kolkata"

    assert relay_back.step == "relay_back"
    assert not relay_back.result.is_error
    relay_output = json.loads(relay_back.result.output)
    # proves real handoff: relay_back's *actual* source was whatever
    # to_kolkata really produced, not a hardcoded "Asia/Kolkata" in the file
    assert relay_output["source"]["timezone"] == "Asia/Kolkata"
    assert relay_output["target"]["timezone"] == "UTC"


def test_swarm_session_raises_for_unknown_agent_in_pipeline(populated_registry):
    contract = {
        "swarm_id": "bad.swarm.v1",
        "version": "1.0.0",
        "agents": {"agent_a": {"behavior_contract": "research-agent.behavior.yaml"}},
        "pipeline": [{"step": "s1", "agent": "nonexistent_agent", "capability": "time.convert", "arguments": {}}],
    }
    session = swarm.SwarmSession(contract, registry_dir=populated_registry, base_dir=EXAMPLES_DIR)
    with pytest.raises(swarm.SwarmExecutionError, match="nonexistent_agent"):
        session.run_pipeline()


def test_swarm_session_resolves_behavior_contract_relative_to_swarm_file_dir(populated_registry):
    """base_dir defaults to Path.cwd() only for direct dict construction;
    session_from_file() must resolve agents.*.behavior_contract relative to
    the swarm file's own directory regardless of the caller's CWD."""
    session = swarm.session_from_file(EXAMPLES_DIR / "time-relay.swarm.yaml", registry_dir=populated_registry)
    assert "agent_a" in session._sessions
    assert "agent_b" in session._sessions

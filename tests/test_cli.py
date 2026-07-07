import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from thinkingfabric.cli import main

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run(args, env=None):
    runner = CliRunner()
    return runner.invoke(main, args, env=env)


def test_validate_success(github_example_path):
    result = _run(["validate", str(github_example_path)])
    assert result.exit_code == 0
    assert "VALID" in result.output


def test_validate_failure(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: BAD ID\nversion: x\n")
    result = _run(["validate", str(bad)])
    assert result.exit_code == 1
    assert "does not match" in result.output  # regex message must survive markup escaping intact
    assert "[a-z0-9]" in result.output


def test_inspect_renders_profile(github_example_path):
    result = _run(["inspect", str(github_example_path)])
    assert result.exit_code == 0
    assert "Capability Profile" in result.output
    assert "github.search.code" in result.output


def test_keygen_sign_verify_end_to_end(tmp_path, time_example_path):
    key_dir = tmp_path / "keys"
    keygen_result = _run(["keygen", "--name", "test", "--key-dir", str(key_dir)])
    assert keygen_result.exit_code == 0
    assert (key_dir / "test.pem").exists()

    contract_copy = tmp_path / "signed.capability.yaml"
    contract_copy.write_text(time_example_path.read_text())

    sign_result = _run(["sign", str(contract_copy), "--key", str(key_dir / "test.pem")])
    assert sign_result.exit_code == 0

    verify_result = _run(["verify", str(contract_copy)])
    assert verify_result.exit_code == 0
    assert "VALID SIGNATURE" in verify_result.output


def test_keygen_refuses_to_overwrite_existing_key(tmp_path):
    key_dir = tmp_path / "keys"
    first = _run(["keygen", "--name", "test", "--key-dir", str(key_dir)])
    assert first.exit_code == 0

    second = _run(["keygen", "--name", "test", "--key-dir", str(key_dir)])
    assert second.exit_code != 0


def test_verify_unsigned_contract_fails(github_example_path):
    result = _run(["verify", str(github_example_path)])
    assert result.exit_code == 1
    assert "INVALID" in result.output


def test_verify_tampered_contract_fails(tmp_path, time_example_path):
    key_dir = tmp_path / "keys"
    _run(["keygen", "--name", "test", "--key-dir", str(key_dir)])

    contract_copy = tmp_path / "signed.capability.yaml"
    contract_copy.write_text(time_example_path.read_text())
    _run(["sign", str(contract_copy), "--key", str(key_dir / "test.pem")])

    import yaml

    data = yaml.safe_load(contract_copy.read_text())
    data["purpose"] = "tampered after signing"
    contract_copy.write_text(yaml.safe_dump(data, sort_keys=False))

    result = _run(["verify", str(contract_copy)])
    assert result.exit_code == 1
    assert "INVALID" in result.output


def test_publish_then_list(github_example_path, registry_dir):
    publish_result = _run(["publish", str(github_example_path), "--registry-dir", str(registry_dir)])
    assert publish_result.exit_code == 0

    list_result = _run(["list", "--registry-dir", str(registry_dir)])
    assert list_result.exit_code == 0
    assert "github.search.code" in list_result.output


def test_search_no_match(registry_dir):
    result = _run(["search", "nothing.here", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 0
    assert "no capability matching" in result.output


def test_search_with_match_renders_profile(populated_registry):
    """The only prior `search` test was the no-match branch — this one was
    never actually exercised, found via a coverage check."""
    result = _run(["search", "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "Capability Profile" in result.output
    assert "time.convert" in result.output


def test_list_empty_registry_shows_message(registry_dir):
    result = _run(["list", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 0
    assert "empty registry" in result.output


def test_plan_success_without_json_prints_reason(populated_registry):
    """test_plan_json_output only covers the --json branch — the plain-text
    success branch (the green "selected ..." line) was never hit before."""
    result = _run(["plan", "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "selected time.convert" in result.output


def test_plan_json_output(populated_registry):
    result = _run(["plan", "time.convert", "--json", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    import json

    data = json.loads(result.output)
    assert data["chosen"]["id"] == "time.convert"


def test_plan_unreachable_min_trust_exits_nonzero(populated_registry):
    result = _run(["plan", "time.convert", "--min-trust", "999", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1


def test_plan_rejects_capability_requiring_permissions_by_default(populated_registry):
    """The real fix for a real gap: github-search-code.capability.yaml
    declares permissions: [internet, github]. Without --allow-permission,
    it must not be selectable — secure by default, not just documented."""
    result = _run(["plan", "github.search.code", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    assert "permissions" in result.output


def test_plan_selects_capability_when_permissions_explicitly_allowed(populated_registry):
    result = _run([
        "plan", "github.search.code",
        "--allow-permission", "internet",
        "--allow-permission", "github",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "selected github.search.code" in result.output


def test_run_refuses_capability_requiring_permissions_by_default(populated_registry):
    """tf run must not even attempt execution — the gate fires at the
    Planner stage, before the Runtime is ever reached."""
    result = _run(["run", "github.search.code", "--arg", "q=test", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    assert "permissions" in result.output
    assert "executing" not in result.output  # never got as far as trying to run it


def test_run_executes_real_capability_end_to_end(populated_registry):
    result = _run([
        "run", "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "result" in result.output


def test_behavior_validate_success(research_agent_behavior_path, populated_registry):
    result = _run(["behavior", "validate", str(research_agent_behavior_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "VALID" in result.output
    assert "research.agent.v1" in result.output


def test_behavior_validate_failure_reports_risk_parity_violation(tmp_path, populated_registry):
    import yaml

    bad = tmp_path / "bad.behavior.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "contract_id": "too.permissive.v1",
                "version": "1.0.0",
                "tools": {"allowed_capabilities": ["github.search.code"]},
                "execution": {"max_tool_calls": 5, "timeout_seconds": 60},
                "risk": {"risk_level": "low"},
                "governance": {"hitl_required": False},
            }
        )
    )
    result = _run(["behavior", "validate", str(bad), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    assert "medium" in result.output


def test_behavior_validate_delegate_success(research_agent_delegate_behavior_path, populated_registry):
    result = _run(["behavior", "validate", str(research_agent_delegate_behavior_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "VALID" in result.output
    assert "research.agent.delegate.v1" in result.output


def test_behavior_validate_rejects_delegate_that_widens_permissions(tmp_path, populated_registry):
    import yaml

    parent = tmp_path / "parent.behavior.yaml"
    parent.write_text(
        yaml.safe_dump(
            {
                "contract_id": "parent.v1",
                "version": "1.0.0",
                "tools": {"allowed_capabilities": ["time.convert"]},
                "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
                "risk": {"risk_level": "low"},
                "governance": {"hitl_required": False},
            }
        )
    )
    child = tmp_path / "child.behavior.yaml"
    child.write_text(
        yaml.safe_dump(
            {
                "contract_id": "child.v1",
                "version": "1.0.0",
                "delegation": {"delegated_from": "parent.behavior.yaml"},
                "tools": {"allowed_capabilities": ["github.search.code"]},
                "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": ["internet", "github"]},
                "risk": {"risk_level": "medium"},
                "governance": {"hitl_required": False},
            }
        )
    )
    result = _run(["behavior", "validate", str(child), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    assert "delegation violation" in result.output


def test_behavior_sign_and_verify_round_trip(tmp_path, research_agent_behavior_path):
    key_dir = tmp_path / "keys"
    _run(["keygen", "--name", "behaviorsigntest", "--key-dir", str(key_dir)])

    contract_copy = tmp_path / "signed.behavior.yaml"
    contract_copy.write_text(research_agent_behavior_path.read_text())

    sign_result = _run(["behavior", "sign", str(contract_copy), "--key", str(key_dir / "behaviorsigntest.pem")])
    assert sign_result.exit_code == 0

    verify_result = _run(["behavior", "verify", str(contract_copy)])
    assert verify_result.exit_code == 0
    assert "VALID SIGNATURE" in verify_result.output


def test_behavior_verify_tampered_contract_fails(tmp_path, research_agent_behavior_path):
    import yaml

    key_dir = tmp_path / "keys"
    _run(["keygen", "--name", "behaviorsigntest", "--key-dir", str(key_dir)])

    contract_copy = tmp_path / "signed.behavior.yaml"
    contract_copy.write_text(research_agent_behavior_path.read_text())
    _run(["behavior", "sign", str(contract_copy), "--key", str(key_dir / "behaviorsigntest.pem")])

    signed = yaml.safe_load(contract_copy.read_text())
    signed["execution"]["max_tool_calls"] = 999
    contract_copy.write_text(yaml.safe_dump(signed))

    result = _run(["behavior", "verify", str(contract_copy)])
    assert result.exit_code == 1


def test_behavior_inspect_shows_delegation(research_agent_delegate_behavior_path):
    result = _run(["behavior", "inspect", str(research_agent_delegate_behavior_path)])
    assert result.exit_code == 0
    assert "research-agent.behavior.yaml" in result.output


def test_behavior_inspect_renders_contract(research_agent_behavior_path):
    result = _run(["behavior", "inspect", str(research_agent_behavior_path)])
    assert result.exit_code == 0
    assert "Behavior Contract" in result.output
    assert "research.agent.v1" in result.output


def test_behavior_run_executes_allowed_capability_end_to_end(research_agent_behavior_path, populated_registry):
    result = _run([
        "behavior", "run", str(research_agent_behavior_path), "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "result" in result.output


def test_behavior_run_refuses_capability_not_allowed(research_agent_behavior_path, populated_registry):
    """research-agent.behavior.yaml only allows time.convert and
    github.search.code (both published in populated_registry) — a query for
    anything else must be refused by BehaviorSession, not silently ignored."""
    result = _run([
        "behavior", "run", str(research_agent_behavior_path), "nothing.published",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 1
    assert "refused" in result.output.lower()


def test_execution_validate_success(time_convert_run_execution_path, populated_registry):
    result = _run(["execution", "validate", str(time_convert_run_execution_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "VALID" in result.output
    assert "run.morning-briefing-time-check.v1" in result.output


def test_execution_validate_failure_unpublished_capability(tmp_path, registry_dir):
    import yaml

    bad = tmp_path / "bad.execution.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "execution_id": "run.bad.v1",
                "version": "1.0.0",
                "intent": {"capability_id": "nothing.published", "arguments": {}},
            }
        )
    )
    result = _run(["execution", "validate", str(bad), "--registry-dir", str(registry_dir)])
    assert result.exit_code == 1
    assert "nothing.published" in result.output


def test_execution_inspect_renders_contract(time_convert_run_execution_path):
    result = _run(["execution", "inspect", str(time_convert_run_execution_path)])
    assert result.exit_code == 0
    assert "Execution Contract" in result.output
    assert "time.convert" in result.output


def test_execution_run_executes_end_to_end(time_convert_run_execution_path, populated_registry):
    result = _run(["execution", "run", str(time_convert_run_execution_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "succeeded" in result.output


def test_execution_run_json_output_reflects_validation_failure(tmp_path, populated_registry):
    import yaml

    bad = tmp_path / "unsatisfiable.execution.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "execution_id": "run.unsatisfiable.v1",
                "version": "1.0.0",
                "intent": {
                    "capability_id": "time.convert",
                    "arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"},
                },
                "validation": {"output_schema": {"type": "object", "required": ["this_field_will_never_exist"]}},
            }
        )
    )
    result = _run(["execution", "run", str(bad), "--json", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    import json

    data = json.loads(result.output)
    assert data["succeeded"] is False
    assert data["validation_errors"]


def test_swarm_validate_success(time_relay_swarm_path, populated_registry):
    result = _run(["swarm", "validate", str(time_relay_swarm_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "VALID" in result.output
    assert "time.relay.v1" in result.output
    assert "2 agent" in result.output
    assert "2 step" in result.output


def test_swarm_inspect_renders_contract(time_relay_swarm_path):
    result = _run(["swarm", "inspect", str(time_relay_swarm_path)])
    assert result.exit_code == 0
    assert "Swarm Contract" in result.output
    assert "agent_a" in result.output
    assert "to_kolkata" in result.output


def test_swarm_run_executes_real_two_step_pipeline(time_relay_swarm_path, populated_registry):
    result = _run(["swarm", "run", str(time_relay_swarm_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "to_kolkata" in result.output
    assert "relay_back" in result.output
    assert result.output.count("ok") >= 2


def test_swarm_run_json_output(time_relay_swarm_path, populated_registry):
    """Two --json outputs get printed back to back (one per step); rich
    pretty-prints each across multiple lines, so parsing requires
    raw_decode()'s "consume one value, report where it ended" behavior
    rather than naive line- or brace-splitting."""
    result = _run(["swarm", "run", str(time_relay_swarm_path), "--json", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    import json

    decoder = json.JSONDecoder()
    text = result.output
    payloads = []
    idx = 0
    while idx < len(text):
        if text[idx].isspace():
            idx += 1
            continue
        obj, end = decoder.raw_decode(text, idx)
        payloads.append(obj)
        idx = end
    assert len(payloads) == 2
    assert payloads[0]["step"] == "to_kolkata"
    assert payloads[1]["step"] == "relay_back"


def test_graph_show_renders_dependency_tree_with_no_dependencies(populated_registry):
    result = _run(["graph", "show", "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "time.convert" in result.output


def test_graph_show_marks_missing_dependency(registry_dir):
    import yaml

    src_dir = registry_dir.parent / "sources"
    src_dir.mkdir(exist_ok=True)
    path = src_dir / "a.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "test.a",
                "version": "1.0.0",
                "publisher": "p",
                "purpose": "x",
                "capabilities": ["test.a"],
                "inputs": {"type": "object"},
                "outputs": {"type": "object"},
                "dependencies": ["nothing.published"],
            }
        )
    )
    from thinkingfabric import registry as registry_module

    registry_module.publish(path, registry_dir)

    result = _run(["graph", "show", "test.a", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 0
    assert "nothing.published" in result.output
    assert "MISSING" in result.output


def test_graph_show_unknown_capability_fails_cleanly(registry_dir):
    result = _run(["graph", "show", "nothing.here", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 1


def test_graph_show_renders_specializes_and_composes_sections(registry_dir):
    import yaml

    from thinkingfabric import registry as registry_module

    src_dir = registry_dir.parent / "sources"
    src_dir.mkdir(exist_ok=True)

    general = src_dir / "general.yaml"
    general.write_text(
        yaml.safe_dump(
            {
                "id": "general.tool",
                "version": "1.0.0",
                "publisher": "p",
                "purpose": "x",
                "capabilities": ["general.tool"],
                "inputs": {"type": "object"},
                "outputs": {"type": "object"},
            }
        )
    )
    registry_module.publish(general, registry_dir)

    member = src_dir / "member.yaml"
    member.write_text(
        yaml.safe_dump(
            {
                "id": "member.tool",
                "version": "1.0.0",
                "publisher": "p",
                "purpose": "x",
                "capabilities": ["member.tool"],
                "inputs": {"type": "object"},
                "outputs": {"type": "object"},
            }
        )
    )
    registry_module.publish(member, registry_dir)

    specific = src_dir / "specific.yaml"
    specific.write_text(
        yaml.safe_dump(
            {
                "id": "specific.tool",
                "version": "1.0.0",
                "publisher": "p",
                "purpose": "x",
                "capabilities": ["specific.tool"],
                "inputs": {"type": "object"},
                "outputs": {"type": "object"},
                "specializes": "general.tool",
                "composes": ["member.tool", "nothing.published"],
            }
        )
    )
    registry_module.publish(specific, registry_dir)

    result = _run(["graph", "show", "specific.tool", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 0
    assert "Composes" in result.output
    assert "member.tool" in result.output
    assert "nothing.published" in result.output
    assert "MISSING" in result.output
    assert "Specializes" in result.output
    assert "general.tool" in result.output

    reverse_result = _run(["graph", "show", "general.tool", "--registry-dir", str(registry_dir)])
    assert reverse_result.exit_code == 0
    assert "Specialized by" in reverse_result.output
    assert "specific.tool" in reverse_result.output


def test_benchmark_reports_measured_vs_declared(populated_registry):
    result = _run([
        "benchmark", "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--runs", "2",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "measured" in result.output
    assert "declared" in result.output


def test_ask_fails_cleanly_without_api_key(populated_registry):
    result = _run(["ask", "convert 9am UTC to Kolkata time", "--registry-dir", str(populated_registry)], env={"OPENROUTER_API_KEY": ""})
    assert result.exit_code == 1
    assert "OPENROUTER_API_KEY" in result.output


@pytest.mark.llm
@pytest.mark.skipif(not os.environ.get("OPENROUTER_API_KEY"), reason="needs a real, non-empty OPENROUTER_API_KEY")
def test_ask_translates_and_executes_a_real_conversion(populated_registry):
    result = _run([
        "ask", "convert 9am UTC to Kolkata time",
        "--model", "openai/gpt-oss-20b:free",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "time.convert" in result.output
    assert "Kolkata" in result.output


@pytest.mark.llm
@pytest.mark.skipif(not os.environ.get("OPENROUTER_API_KEY"), reason="needs a real, non-empty OPENROUTER_API_KEY")
def test_ask_dry_run_does_not_execute(populated_registry):
    result = _run([
        "ask", "convert 9am UTC to Kolkata time",
        "--model", "openai/gpt-oss-20b:free",
        "--registry-dir", str(populated_registry),
        "--dry-run",
    ])
    assert result.exit_code == 0
    assert "not executing" in result.output


def test_run_with_sign_receipt_records_a_verifiable_receipt(tmp_path, populated_registry):
    key_dir = tmp_path / "keys"
    _run(["keygen", "--name", "receipttest", "--key-dir", str(key_dir)])

    result = _run([
        "run", "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--registry-dir", str(populated_registry),
        "--sign-receipt", str(key_dir / "receipttest.pem"),
    ])
    assert result.exit_code == 0
    assert "receipt recorded" in result.output

    verify_result = _run(["receipts", "verify", "time.convert", "--registry-dir", str(populated_registry)])
    assert verify_result.exit_code == 0
    assert "VALID" in verify_result.output

    chain_result = _run(["receipts", "chain", "time.convert", "--registry-dir", str(populated_registry)])
    assert chain_result.exit_code == 0
    assert "time.convert@1.0.0" in chain_result.output


def test_run_without_sign_receipt_records_no_receipt(populated_registry):
    result = _run([
        "run", "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "receipt recorded" not in result.output

    chain_result = _run(["receipts", "chain", "time.convert", "--registry-dir", str(populated_registry)])
    assert chain_result.exit_code == 0
    assert "no receipts recorded" in chain_result.output


def test_receipts_verify_unknown_capability_fails_cleanly(registry_dir):
    result = _run(["receipts", "verify", "nothing.here", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 1


def test_bom_show_renders_cyclonedx_json(populated_registry):
    import json

    result = _run(["bom", "show", "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["bomFormat"] == "CycloneDX"
    assert payload["metadata"]["component"]["name"] == "time.convert"


def test_bom_show_unknown_capability_fails_cleanly(registry_dir):
    result = _run(["bom", "show", "nothing.here", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 1


def test_bom_show_with_sign_produces_a_verifiable_bom(tmp_path, populated_registry):
    import json

    key_dir = tmp_path / "keys"
    _run(["keygen", "--name", "bomtest", "--key-dir", str(key_dir)])

    result = _run(["bom", "show", "time.convert", "--registry-dir", str(populated_registry), "--sign", str(key_dir / "bomtest.pem")])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert "signature" in payload

    from thinkingfabric.signing import verify_contract

    assert verify_contract(payload).valid is True


def test_bom_show_with_out_writes_to_file(tmp_path, populated_registry):
    import json

    out_path = tmp_path / "bom.json"
    result = _run(["bom", "show", "time.convert", "--registry-dir", str(populated_registry), "--out", str(out_path)])
    assert result.exit_code == 0
    payload = json.loads(out_path.read_text())
    assert payload["bomFormat"] == "CycloneDX"


def test_bom_diff_reports_no_drift(tmp_path, populated_registry):
    out_path = tmp_path / "bom.json"
    _run(["bom", "show", "time.convert", "--registry-dir", str(populated_registry), "--out", str(out_path)])

    result = _run(["bom", "diff", str(out_path), "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "NO DRIFT" in result.output


def test_bom_diff_detects_a_real_change(tmp_path, populated_registry):
    import yaml

    out_path = tmp_path / "bom.json"
    _run(["bom", "show", "time.convert", "--registry-dir", str(populated_registry), "--out", str(out_path)])

    contract_path = populated_registry / "time.convert@1.0.0.yaml"
    contract = yaml.safe_load(contract_path.read_text())
    contract["license"] = "Apache-2.0"
    contract_path.write_text(yaml.safe_dump(contract))

    result = _run(["bom", "diff", str(out_path), "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    assert "DRIFT DETECTED" in result.output
    assert "MIT" in result.output
    assert "Apache-2.0" in result.output


def test_bom_diff_unknown_capability_fails_cleanly(tmp_path, registry_dir):
    bom_path = tmp_path / "bom.json"
    bom_path.write_text("{}")
    result = _run(["bom", "diff", str(bom_path), "nothing.here", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 1


def test_eval_validate_success(time_convert_eval_path):
    result = _run(["eval", "validate", str(time_convert_eval_path)])
    assert result.exit_code == 0
    assert "VALID" in result.output
    assert "kind=capability" in result.output


def test_eval_validate_failure(tmp_path):
    bad = tmp_path / "bad.eval.yaml"
    bad.write_text("eval_id: x.v1\nversion: 1.0.0\n")
    result = _run(["eval", "validate", str(bad)])
    assert result.exit_code == 1


def test_eval_run_capability_kind_all_pass(time_convert_eval_path, populated_registry):
    result = _run(["eval", "run", str(time_convert_eval_path), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "3/3 passed" in result.output


def test_eval_run_capability_kind_json_output(time_convert_eval_path, populated_registry):
    import json

    result = _run(["eval", "run", str(time_convert_eval_path), "--registry-dir", str(populated_registry), "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["passed"] == 3
    assert payload["total"] == 3


def test_eval_run_with_update_contract_writes_real_measured_score(tmp_path, time_convert_eval_path, populated_registry):
    import yaml

    contract_copy = tmp_path / "time-convert.capability.yaml"
    contract_copy.write_text((REPO_ROOT / "EXAMPLES" / "time-convert.capability.yaml").read_text())

    result = _run([
        "eval", "run", str(time_convert_eval_path),
        "--registry-dir", str(populated_registry),
        "--update-contract", str(contract_copy),
    ])
    assert result.exit_code == 0
    assert "updated" in result.output

    updated = yaml.safe_load(contract_copy.read_text())
    entry = next(b for b in updated["quality"]["benchmarks"] if b["name"] == "time.convert.correctness.v1")
    assert entry["score"] == 1.0
    assert entry["n"] == 3


def test_eval_run_capability_kind_fails_when_a_case_fails(tmp_path, populated_registry):
    import yaml

    eval_suite = yaml.safe_load((REPO_ROOT / "EXAMPLES" / "time-convert.eval.yaml").read_text())
    eval_suite["cases"] = eval_suite["cases"][:1]
    eval_suite["cases"][0]["expect_output_schema"]["properties"]["time_difference"]["const"] = "+99.0h"
    bad_eval = tmp_path / "bad.eval.yaml"
    bad_eval.write_text(yaml.safe_dump(eval_suite))

    result = _run(["eval", "run", str(bad_eval), "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1
    assert "FAIL" in result.output


def test_eval_run_ask_kind_rejects_update_contract(ask_routing_eval_path, populated_registry, tmp_path):
    contract_copy = tmp_path / "time-convert.capability.yaml"
    contract_copy.write_text((REPO_ROOT / "EXAMPLES" / "time-convert.capability.yaml").read_text())
    result = _run([
        "eval", "run", str(ask_routing_eval_path),
        "--registry-dir", str(populated_registry),
        "--update-contract", str(contract_copy),
    ], env={"OPENROUTER_API_KEY": "sk-or-fake-not-actually-called"})
    assert result.exit_code == 1
    assert "only applies to kind: capability" in result.output


def test_eval_run_ask_kind_fails_cleanly_without_api_key(ask_routing_eval_path, populated_registry):
    result = _run(["eval", "run", str(ask_routing_eval_path), "--registry-dir", str(populated_registry)], env={"OPENROUTER_API_KEY": ""})
    assert result.exit_code == 1
    assert "OPENROUTER_API_KEY" in result.output


@pytest.mark.llm
@pytest.mark.skipif(not os.environ.get("OPENROUTER_API_KEY"), reason="needs a real, non-empty OPENROUTER_API_KEY")
def test_eval_run_ask_kind_against_real_api(ask_routing_eval_path, populated_registry):
    result = _run([
        "eval", "run", str(ask_routing_eval_path),
        "--registry-dir", str(populated_registry),
        "--model", "openai/gpt-oss-20b:free",
    ])
    assert result.exit_code == 0
    assert "3/3 passed" in result.output

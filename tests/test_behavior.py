import json
from pathlib import Path

import pytest
import yaml

from thinkingfabric import behavior
from thinkingfabric.contract import contract_key

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_bundled_schema_matches_spec_source_of_truth():
    """Same guard as test_schema.py's capability-schema equivalent — keeps
    the package's bundled copy from silently drifting from the canonical
    SPEC/behavior.schema.json."""
    spec_path = REPO_ROOT / "SPEC" / "behavior.schema.json"
    assert json.loads(spec_path.read_text()) == behavior.load_schema()


def test_valid_behavior_contract_passes_schema(research_agent_behavior_path):
    contract = yaml.safe_load(research_agent_behavior_path.read_text())
    behavior.validate_schema(contract)  # should not raise


def test_missing_required_fields_rejected():
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.validate_schema({"contract_id": "x.y", "version": "1.0.0"})
    errors = "\n".join(exc_info.value.errors)
    assert "tools" in errors
    assert "execution" in errors
    assert "risk" in errors
    assert "governance" in errors


def test_implied_risk_level_none_declared_is_low():
    assert behavior.implied_risk_level({"permissions": []}) == "low"


def test_implied_risk_level_network_permission_is_medium():
    assert behavior.implied_risk_level({"permissions": ["internet", "github"]}) == "medium"


def test_implied_risk_level_filesystem_permission_is_high():
    assert behavior.implied_risk_level({"permissions": ["filesystem"]}) == "high"


def test_resolve_allowed_capabilities_raises_for_unpublished_entry(registry_dir):
    contract = {"tools": {"allowed_capabilities": ["nothing.published"]}}
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.resolve_allowed_capabilities(contract, registry_dir)
    assert "nothing.published" in exc_info.value.errors[0]


def test_resolve_allowed_capabilities_supports_prefix_match(populated_registry):
    contract = {"tools": {"allowed_capabilities": ["github.search"]}}
    resolved = behavior.resolve_allowed_capabilities(contract, populated_registry)
    assert [contract_key(c) for c in resolved] == ["github.search.code@1.0.0"]


def test_check_risk_parity_passes_for_research_agent_example(research_agent_behavior_path, populated_registry):
    contract = yaml.safe_load(research_agent_behavior_path.read_text())
    resolved = behavior.resolve_allowed_capabilities(contract, populated_registry)
    behavior.check_risk_parity(contract, resolved)  # should not raise


def test_check_risk_parity_rejects_low_ceiling_for_medium_risk_capability(populated_registry):
    """github.search.code declares permissions [internet, github] -> implied
    'medium'. A contract claiming risk_level: low while allowing it must be
    rejected — this is the real fix UTCD calls Risk Inheritance."""
    contract = {
        "tools": {"allowed_capabilities": ["github.search.code"]},
        "risk": {"risk_level": "low"},
    }
    resolved = behavior.resolve_allowed_capabilities(contract, populated_registry)
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.check_risk_parity(contract, resolved)
    assert "github.search.code" in exc_info.value.errors[0]
    assert "medium" in exc_info.value.errors[0]


def test_check_sandbox_requirement_ignored_when_not_required(populated_registry):
    """require_sandbox absent/false must not affect anything — every
    existing capability in EXAMPLES/ has no resource_limits declared, and
    that must keep working."""
    contract = {"risk": {"require_sandbox": False}}
    resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["time.convert"]}}, populated_registry)
    behavior.check_sandbox_requirement(contract, resolved)  # should not raise


def test_check_sandbox_requirement_rejects_capability_without_resource_limits(populated_registry):
    """time.convert declares no wraps.resource_limits — a contract requiring
    a sandbox must reject it, the real fix that gives require_sandbox actual
    teeth instead of being purely declarative."""
    contract = {"risk": {"require_sandbox": True}}
    resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["time.convert"]}}, populated_registry)
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.check_sandbox_requirement(contract, resolved)
    assert "time.convert" in exc_info.value.errors[0]
    assert "resource_limits" in exc_info.value.errors[0]


def test_check_sandbox_requirement_passes_when_resource_limits_declared(populated_registry):
    contract = {"risk": {"require_sandbox": True}}
    capability_with_limits = {
        "id": "sandboxed.tool",
        "version": "1.0.0",
        "wraps": {"protocol": "mcp", "reference": "x", "resource_limits": {"max_memory_mb": 256}},
    }
    behavior.check_sandbox_requirement(contract, [capability_with_limits])  # should not raise


def test_load_and_validate_end_to_end(research_agent_behavior_path, populated_registry):
    contract = behavior.load_and_validate(research_agent_behavior_path, populated_registry)
    assert contract["contract_id"] == "research.agent.v1"


def test_load_and_validate_raises_for_missing_capability(tmp_path, populated_registry):
    bad = tmp_path / "bad.behavior.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "contract_id": "bad.v1",
                "version": "1.0.0",
                "tools": {"allowed_capabilities": ["nothing.published"]},
                "execution": {"max_tool_calls": 1, "timeout_seconds": 10},
                "risk": {"risk_level": "low"},
                "governance": {"hitl_required": False},
            }
        )
    )
    with pytest.raises(behavior.BehaviorContractError):
        behavior.load_and_validate(bad, populated_registry)


# --- BehaviorSession: real enforcement, real execution, no mocks ---


def _time_only_contract(**overrides) -> dict:
    contract = {
        "contract_id": "time.only.v1",
        "version": "1.0.0",
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 2, "timeout_seconds": 60},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    contract.update(overrides)
    return contract


def test_behavior_session_executes_allowed_capability_for_real(populated_registry):
    session = behavior.BehaviorSession(_time_only_contract(), registry_dir=populated_registry)
    result = session.run("time.convert", {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})
    assert not result.is_error
    assert session.calls_made == 1


def test_behavior_session_refuses_capability_not_in_allowed_list(populated_registry):
    session = behavior.BehaviorSession(_time_only_contract(), registry_dir=populated_registry)
    with pytest.raises(behavior.BehaviorViolation, match="no allowed capability"):
        session.run("github.search.code", {"q": "test"})
    assert session.calls_made == 0


def test_behavior_session_enforces_max_tool_calls(populated_registry):
    session = behavior.BehaviorSession(_time_only_contract(execution={"max_tool_calls": 1, "timeout_seconds": 60}), registry_dir=populated_registry)
    session.run("time.convert", {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})
    with pytest.raises(behavior.BehaviorViolation, match="max_tool_calls budget"):
        session.run("time.convert", {"source_timezone": "UTC", "time": "10:00", "target_timezone": "UTC"})


def test_behavior_session_enforces_timeout_seconds(populated_registry):
    """Simulate elapsed time deterministically (no real sleep) rather than
    waiting out a real timeout — same reasoning as this project's other
    timing-sensitive tests: real sleeps under a slow/loaded CI runner are
    flaky in both directions."""
    session = behavior.BehaviorSession(_time_only_contract(execution={"max_tool_calls": 10, "timeout_seconds": 5}), registry_dir=populated_registry)
    session._started_at -= 10  # pretend 10s have already elapsed against a 5s budget
    with pytest.raises(behavior.BehaviorViolation, match="timeout_seconds budget"):
        session.run("time.convert", {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})


def test_behavior_session_enforces_hitl_required_without_approval(populated_registry):
    session = behavior.BehaviorSession(_time_only_contract(governance={"hitl_required": True}), registry_dir=populated_registry)
    with pytest.raises(behavior.BehaviorViolation, match="human-in-the-loop"):
        session.run("time.convert", {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})


def test_behavior_session_hitl_required_with_approval_callback_returning_false(populated_registry):
    session = behavior.BehaviorSession(
        _time_only_contract(governance={"hitl_required": True}), registry_dir=populated_registry, approve=lambda cap_id, args: False
    )
    with pytest.raises(behavior.BehaviorViolation, match="human-in-the-loop"):
        session.run("time.convert", {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})


def test_behavior_session_hitl_required_with_approval_callback_returning_true(populated_registry):
    session = behavior.BehaviorSession(
        _time_only_contract(governance={"hitl_required": True}), registry_dir=populated_registry, approve=lambda cap_id, args: True
    )
    result = session.run("time.convert", {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})
    assert not result.is_error
    assert session.calls_made == 1


def test_behavior_session_forwards_allowed_permissions_to_planner(research_agent_behavior_path, populated_registry):
    """research-agent.behavior.yaml declares allowed_permissions: [internet,
    github] — without that forwarding, github.search.code (which declares
    those exact permissions) would be rejected by the Planner's own
    secure-by-default permission gate, same as if `tf run` were called with
    no --allow-permission flags at all."""
    contract = yaml.safe_load(research_agent_behavior_path.read_text())
    session = behavior.BehaviorSession(contract, registry_dir=populated_registry)
    trace = session.plan("github.search.code")
    assert trace.chosen is not None
    assert trace.chosen["id"] == "github.search.code"


def test_behavior_session_rejects_contract_that_fails_risk_parity(populated_registry):
    bad_contract = {
        "contract_id": "too.permissive.v1",
        "version": "1.0.0",
        "tools": {"allowed_capabilities": ["github.search.code"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60},
        "risk": {"risk_level": "low"},  # implied risk is "medium" — should fail at construction
        "governance": {"hitl_required": False},
    }
    with pytest.raises(behavior.BehaviorContractError):
        behavior.BehaviorSession(bad_contract, registry_dir=populated_registry)


def test_check_delegation_passes_for_a_genuine_subset(populated_registry):
    parent = {"contract_id": "parent.v1", "execution": {"allowed_permissions": ["internet", "github"]}}
    child = {"contract_id": "child.v1", "execution": {"allowed_permissions": ["internet"]}}
    parent_resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["github.search.code", "time.convert"]}}, populated_registry)
    child_resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["time.convert"]}}, populated_registry)
    behavior.check_delegation(child, child_resolved, parent, parent_resolved)  # should not raise


def test_check_delegation_rejects_a_wider_capability_set(populated_registry):
    parent = {"contract_id": "parent.v1", "execution": {"allowed_permissions": []}}
    child = {"contract_id": "child.v1", "execution": {"allowed_permissions": []}}
    parent_resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["time.convert"]}}, populated_registry)
    child_resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["time.convert", "github.search.code"]}}, populated_registry)
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.check_delegation(child, child_resolved, parent, parent_resolved)
    assert "delegation violation" in exc_info.value.errors[0]
    assert "github.search.code" in exc_info.value.errors[0]


def test_check_delegation_rejects_a_wider_permission_set(populated_registry):
    parent = {"contract_id": "parent.v1", "execution": {"allowed_permissions": []}}
    child = {"contract_id": "child.v1", "execution": {"allowed_permissions": ["internet"]}}
    resolved = behavior.resolve_allowed_capabilities({"tools": {"allowed_capabilities": ["time.convert"]}}, populated_registry)
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.check_delegation(child, resolved, parent, resolved)
    assert "delegation violation" in exc_info.value.errors[0]
    assert "internet" in exc_info.value.errors[0]


def test_load_and_validate_resolves_delegation_chain_from_a_real_file(research_agent_delegate_behavior_path, populated_registry):
    contract = behavior.load_and_validate(research_agent_delegate_behavior_path, populated_registry)
    assert contract["delegation"]["delegated_from"] == "research-agent.behavior.yaml"


def test_load_and_validate_rejects_delegate_with_wider_permissions(tmp_path, populated_registry):
    parent_path = tmp_path / "parent.behavior.yaml"
    parent_path.write_text(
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
    child_path = tmp_path / "child.behavior.yaml"
    child_path.write_text(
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
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.load_and_validate(child_path, populated_registry)
    assert "delegation violation" in exc_info.value.errors[0]


def test_behavior_session_enforces_delegation_for_real(research_agent_delegate_behavior_path, populated_registry):
    """End-to-end: constructing a BehaviorSession from the delegate example
    succeeds (a genuine narrowing), and the session can only ever plan
    within its own narrowed allow-list — not the parent's wider one."""
    contract = yaml.safe_load(research_agent_delegate_behavior_path.read_text())
    session = behavior.BehaviorSession(contract, registry_dir=populated_registry, base_dir=research_agent_delegate_behavior_path.parent)
    trace = session.plan("time.convert")
    assert trace.chosen is not None

    denied_trace = session.plan("github.search.code")
    assert denied_trace.chosen is None  # not in this delegate's own (narrower) allow-list


def _write_behavior_yaml(path: Path, contract: dict) -> None:
    path.write_text(yaml.safe_dump(contract))


def test_delegate_that_widens_shipped_example_permissions_is_rejected(tmp_path, populated_registry):
    """Real stress test on the actual shipped example, not a synthetic
    fixture: research-agent.behavior.yaml (the delegator) declares
    execution.allowed_permissions: [internet, github]. A delegate that adds
    'aws' — a permission the delegator never declared — must be rejected,
    proving subset enforcement is real and not just the field's presence."""
    parent = yaml.safe_load((REPO_ROOT / "EXAMPLES" / "research-agent.behavior.yaml").read_text())
    _write_behavior_yaml(tmp_path / "research-agent.behavior.yaml", parent)

    child = yaml.safe_load((REPO_ROOT / "EXAMPLES" / "research-agent-delegate.behavior.yaml").read_text())
    child["execution"]["allowed_permissions"] = ["aws"]
    child_path = tmp_path / "widened.behavior.yaml"
    _write_behavior_yaml(child_path, child)

    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.load_and_validate(child_path, populated_registry)
    assert "delegation violation" in exc_info.value.errors[0]
    assert "aws" in exc_info.value.errors[0]


def test_three_hop_delegation_is_genuinely_transitive_not_just_immediate_parent(tmp_path, populated_registry):
    """The real test that a two-hop chain can't fake: A is the grandparent
    (time.convert only, no permissions). B delegates from A but is ITSELF
    invalid — it widens to github.search.code/internet/github, which A never
    allowed. C delegates from B, and C's own declared set genuinely IS a
    subset of B's declared set (time.convert only, no permissions) — if the
    implementation only compared C against its immediate parent B (never
    re-validating B against A), this would incorrectly pass. It must instead
    fail, surfacing B's own violation against A, because validating C
    recursively re-validates the parent it delegates from."""
    A = {
        "contract_id": "agent.a.v1",
        "version": "1.0.0",
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    _write_behavior_yaml(tmp_path / "A.behavior.yaml", A)

    B = {
        "contract_id": "agent.b.v1",
        "version": "1.0.0",
        "delegation": {"delegated_from": "A.behavior.yaml"},
        "tools": {"allowed_capabilities": ["time.convert", "github.search.code"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": ["internet", "github"]},
        "risk": {"risk_level": "medium"},
        "governance": {"hitl_required": False},
    }
    _write_behavior_yaml(tmp_path / "B.behavior.yaml", B)

    C = {
        "contract_id": "agent.c.v1",
        "version": "1.0.0",
        "delegation": {"delegated_from": "B.behavior.yaml"},
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    c_path = tmp_path / "C.behavior.yaml"
    _write_behavior_yaml(c_path, C)

    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.load_and_validate(c_path, populated_registry)
    assert "agent.b.v1" in exc_info.value.errors[0]
    assert "agent.a.v1" in exc_info.value.errors[0]


def test_three_hop_delegation_with_genuine_subsets_at_every_hop_passes(tmp_path, populated_registry):
    """Companion to the test above: a real 3-hop chain where every hop
    genuinely narrows must still validate successfully — proving the
    recursive check doesn't just reject everything multi-hop."""
    A = {
        "contract_id": "agent.a.v1",
        "version": "1.0.0",
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    _write_behavior_yaml(tmp_path / "A.behavior.yaml", A)

    B = {
        "contract_id": "agent.b.v1",
        "version": "1.0.0",
        "delegation": {"delegated_from": "A.behavior.yaml"},
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    _write_behavior_yaml(tmp_path / "B.behavior.yaml", B)

    C = {
        "contract_id": "agent.c.v1",
        "version": "1.0.0",
        "delegation": {"delegated_from": "B.behavior.yaml"},
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    c_path = tmp_path / "C.behavior.yaml"
    _write_behavior_yaml(c_path, C)

    contract = behavior.load_and_validate(c_path, populated_registry)  # should not raise
    assert contract["contract_id"] == "agent.c.v1"


def test_check_signature_passes_silently_when_no_signature_present():
    behavior.check_signature({"contract_id": "unsigned.v1"})  # should not raise


def test_check_signature_passes_for_a_genuinely_signed_contract():
    from thinkingfabric.signing import generate_keypair, sign_contract

    private_key, _ = generate_keypair()
    contract = {"contract_id": "signed.v1", "tools": {"allowed_capabilities": ["time.convert"]}}
    signed = sign_contract(contract, private_key)
    behavior.check_signature(signed)  # should not raise


def test_check_signature_rejects_a_tampered_signed_contract():
    from thinkingfabric.signing import generate_keypair, sign_contract

    private_key, _ = generate_keypair()
    contract = {"contract_id": "signed.v1", "tools": {"allowed_capabilities": ["time.convert"]}}
    signed = sign_contract(contract, private_key)
    signed["tools"]["allowed_capabilities"].append("github.search.code")  # tamper after signing

    with pytest.raises(behavior.BehaviorContractError, match="signature failed verification"):
        behavior.check_signature(signed)


def test_delegation_rejects_a_tampered_signed_parent(tmp_path, populated_registry):
    """The real end-to-end case this feature exists for: a signed parent
    that's edited after signing (without the original private key) must
    fail delegation validation, not silently accept the tampered content —
    this is the concrete fix for the SECURITY.md gap that nothing stopped
    editing a delegation parent's file once it existed."""
    from thinkingfabric.signing import generate_keypair, sign_contract

    private_key, _ = generate_keypair()
    parent = {
        "contract_id": "parent.v1",
        "version": "1.0.0",
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    signed_parent = sign_contract(parent, private_key)
    _write_behavior_yaml(tmp_path / "parent.behavior.yaml", signed_parent)

    child = {
        "contract_id": "child.v1",
        "version": "1.0.0",
        "delegation": {"delegated_from": "parent.behavior.yaml"},
        "tools": {"allowed_capabilities": ["time.convert"]},
        "execution": {"max_tool_calls": 5, "timeout_seconds": 60, "allowed_permissions": []},
        "risk": {"risk_level": "low"},
        "governance": {"hitl_required": False},
    }
    child_path = tmp_path / "child.behavior.yaml"
    _write_behavior_yaml(child_path, child)

    # Signed parent, untampered: delegation validates fine.
    behavior.load_and_validate(child_path, populated_registry)

    # Now tamper with the parent file directly (no access to the private key)...
    parent_path = tmp_path / "parent.behavior.yaml"
    tampered = yaml.safe_load(parent_path.read_text())
    tampered["execution"]["allowed_permissions"] = ["aws"]  # widen, post-signing
    _write_behavior_yaml(parent_path, tampered)

    # ...and the delegation must now be rejected, because the parent's
    # signature no longer matches its (altered) content.
    with pytest.raises(behavior.BehaviorContractError) as exc_info:
        behavior.load_and_validate(child_path, populated_registry)
    assert "signature failed verification" in exc_info.value.errors[0]


def test_shipped_research_agent_example_is_genuinely_signed_and_verifies():
    """The actual shipped EXAMPLES/research-agent.behavior.yaml is signed
    for real (not a synthetic fixture) so the delegate example demonstrates
    this feature out of the box — confirms it hasn't silently bit-rotted."""
    contract = yaml.safe_load((REPO_ROOT / "EXAMPLES" / "research-agent.behavior.yaml").read_text())
    assert "signature" in contract
    behavior.check_signature(contract)  # should not raise

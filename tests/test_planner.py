import yaml

from thinkingfabric import planner, registry


def _publish_inline(registry_dir, contract: dict, filename: str):
    """Publish a contract built in-memory rather than from a fixture file —
    writes its source YAML to a *separate* scratch dir from registry_dir,
    since registry.search() globs *.yaml directly in registry_dir and would
    otherwise pick up stray source files too (a real bug hit during manual
    testing of this exact scenario)."""
    src_dir = registry_dir.parent / "sources"
    src_dir.mkdir(exist_ok=True)
    path = src_dir / filename
    path.write_text(yaml.safe_dump(contract))
    registry.publish(path, registry_dir)


CHEAP_LOW_TRUST = {
    "id": "test.synthetic.ranking",
    "version": "1.0.0",
    "publisher": "p",
    "purpose": "x",
    "capabilities": ["test.synthetic.ranking"],
    "inputs": {"type": "object"},
    "outputs": {"type": "object"},
    "economics": {"cost_per_call_usd": 0.05},
    "trust": {"score": 60, "security_review": "self-attested"},
}

EXPENSIVE_HIGH_TRUST = {
    **CHEAP_LOW_TRUST,
    "version": "2.0.0",
    "economics": {"cost_per_call_usd": 0.50},
    "trust": {"score": 95, "security_review": "certified", "publisher_verified": True},
    "quality": {"benchmarks": [{"name": "acc", "score": 0.99, "n": 1000}]},
}


def test_plan_picks_highest_trust_when_unconstrained(registry_dir):
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")
    _publish_inline(registry_dir, EXPENSIVE_HIGH_TRUST, "expensive.yaml")

    trace = planner.plan("test.synthetic.ranking", registry_dir)
    assert trace.chosen["version"] == "2.0.0"
    assert len(trace.candidates) == 2


def test_plan_respects_max_cost(registry_dir):
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")
    _publish_inline(registry_dir, EXPENSIVE_HIGH_TRUST, "expensive.yaml")

    trace = planner.plan("test.synthetic.ranking", registry_dir, max_cost=0.10)
    assert trace.chosen["version"] == "1.0.0"
    rejected = [c for c in trace.candidates if not c.meets_constraints]
    assert len(rejected) == 1
    assert "cost" in rejected[0].rejection_reason


def test_plan_returns_none_when_no_candidate_meets_min_trust(registry_dir):
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")

    trace = planner.plan("test.synthetic.ranking", registry_dir, min_trust=99)
    assert trace.chosen is None
    assert "no candidate met constraints" in trace.reason


def test_plan_with_no_matching_capability(registry_dir):
    trace = planner.plan("nothing.published", registry_dir)
    assert trace.chosen is None
    assert "no published capability matches" in trace.reason


def test_execution_trace_json_roundtrip(registry_dir):
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")
    trace = planner.plan("test.synthetic.ranking", registry_dir)
    import json

    data = json.loads(trace.to_json())
    assert data["chosen"]["id"] == "test.synthetic.ranking"
    assert data["query"] == "test.synthetic.ranking"


NEEDS_INTERNET_AND_GITHUB = {
    **CHEAP_LOW_TRUST,
    "id": "test.synthetic.needs.permissions",
    "capabilities": ["test.synthetic.needs.permissions"],
    "permissions": ["internet", "github"],
}


def test_candidate_requiring_permissions_rejected_by_default(registry_dir):
    """The actual fix for a real gap: `permissions` used to be declared but
    never checked anywhere — a contract could need `internet` and still get
    selected and executed with zero enforcement. Secure by default: nothing
    is allowed unless explicitly permitted."""
    _publish_inline(registry_dir, NEEDS_INTERNET_AND_GITHUB, "needs_perms.yaml")

    trace = planner.plan("test.synthetic.needs.permissions", registry_dir)
    assert trace.chosen is None
    assert trace.candidates[0].meets_constraints is False
    assert "permissions" in trace.candidates[0].rejection_reason
    assert "internet" in trace.candidates[0].rejection_reason


def test_candidate_selectable_when_permissions_explicitly_allowed(registry_dir):
    _publish_inline(registry_dir, NEEDS_INTERNET_AND_GITHUB, "needs_perms.yaml")

    trace = planner.plan(
        "test.synthetic.needs.permissions", registry_dir, allowed_permissions={"internet", "github"}
    )
    assert trace.chosen is not None
    assert trace.chosen["id"] == "test.synthetic.needs.permissions"


def test_candidate_rejected_when_only_partially_allowed(registry_dir):
    _publish_inline(registry_dir, NEEDS_INTERNET_AND_GITHUB, "needs_perms.yaml")

    # allows "internet" but not "github" — the contract needs both
    trace = planner.plan("test.synthetic.needs.permissions", registry_dir, allowed_permissions={"internet"})
    assert trace.chosen is None
    assert "github" in trace.candidates[0].rejection_reason
    assert "internet" not in trace.candidates[0].rejection_reason  # only the missing one is named


def test_candidate_with_no_permissions_unaffected_by_default(registry_dir):
    """time-convert-style capabilities (permissions: []) must keep working
    with zero flags — the empty set is a subset of anything, allowed or not."""
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "no_perms.yaml")  # no "permissions" key at all

    trace = planner.plan("test.synthetic.ranking", registry_dir)
    assert trace.chosen is not None


def test_execution_trace_records_allowed_permissions(registry_dir):
    _publish_inline(registry_dir, NEEDS_INTERNET_AND_GITHUB, "needs_perms.yaml")
    trace = planner.plan("test.synthetic.needs.permissions", registry_dir, allowed_permissions={"internet", "github"})
    assert trace.allowed_permissions == frozenset({"internet", "github"})
    data = trace.to_dict()
    assert sorted(data["constraints"]["allowed_permissions"]) == ["github", "internet"]


def test_allowed_capability_ids_defaults_to_unrestricted(registry_dir):
    """Unlike allowed_permissions, omitting allowed_capability_ids entirely
    must not restrict anything — existing callers (plain `tf plan`/`tf run`
    with no Behavior Contract involved) must keep working exactly as before."""
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")
    trace = planner.plan("test.synthetic.ranking", registry_dir)
    assert trace.chosen is not None
    assert trace.allowed_capability_ids is None


def test_allowed_capability_ids_rejects_id_not_in_set(registry_dir):
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")
    trace = planner.plan("test.synthetic.ranking", registry_dir, allowed_capability_ids={"some.other.id"})
    assert trace.chosen is None
    assert "not in Behavior Contract's allowed_capabilities" in trace.candidates[0].rejection_reason


def test_allowed_capability_ids_selects_id_in_set(registry_dir):
    _publish_inline(registry_dir, CHEAP_LOW_TRUST, "cheap.yaml")
    trace = planner.plan("test.synthetic.ranking", registry_dir, allowed_capability_ids={"test.synthetic.ranking"})
    assert trace.chosen is not None
    data = trace.to_dict()
    assert data["constraints"]["allowed_capability_ids"] == ["test.synthetic.ranking"]

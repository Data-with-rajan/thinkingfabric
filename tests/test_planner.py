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

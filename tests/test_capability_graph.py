from thinkingfabric import capability_graph, planner, registry


def _publish_inline(registry_dir, contract: dict, filename: str):
    """Matches test_planner.py's established pattern: publish a contract
    built in memory, writing its source to a separate scratch dir so
    registry.search()'s *.yaml glob doesn't also pick up the source file."""
    import yaml

    src_dir = registry_dir.parent / "sources"
    src_dir.mkdir(exist_ok=True)
    path = src_dir / filename
    path.write_text(yaml.safe_dump(contract))
    registry.publish(path, registry_dir)


BASE = {
    "version": "1.0.0",
    "publisher": "p",
    "purpose": "x",
    "inputs": {"type": "object"},
    "outputs": {"type": "object"},
}


def test_missing_dependencies_empty_for_no_dependencies_field(registry_dir):
    contract = {**BASE, "id": "a", "capabilities": ["a"]}
    backend = registry.LocalFileRegistry(registry_dir)
    assert capability_graph.missing_dependencies(contract, backend) == []


def test_missing_dependencies_detects_unresolvable_dependency(registry_dir):
    contract = {**BASE, "id": "a", "capabilities": ["a"], "dependencies": ["nothing.published"]}
    backend = registry.LocalFileRegistry(registry_dir)
    assert capability_graph.missing_dependencies(contract, backend) == ["nothing.published"]


def test_missing_dependencies_resolves_via_dot_hierarchy_prefix(registry_dir):
    _publish_inline(registry_dir, {**BASE, "id": "github.search.code", "capabilities": ["github.search.code"]}, "dep.yaml")
    contract = {**BASE, "id": "a", "capabilities": ["a"], "dependencies": ["github.search"]}
    backend = registry.LocalFileRegistry(registry_dir)
    assert capability_graph.missing_dependencies(contract, backend) == []


def test_build_dependency_graph_reflects_declared_dependencies():
    contracts = [
        {"id": "a", "dependencies": ["b", "c"]},
        {"id": "b", "dependencies": []},
        {"id": "c"},  # no dependencies key at all
    ]
    graph = capability_graph.build_dependency_graph(contracts)
    assert graph == {"a": ["b", "c"], "b": [], "c": []}


def test_detect_cycles_finds_a_direct_cycle():
    graph = {"a": ["b"], "b": ["a"]}
    cycles = capability_graph.detect_cycles(graph)
    assert any(set(cycle) == {"a", "b"} for cycle in cycles)


def test_detect_cycles_finds_no_cycle_in_a_linear_graph():
    graph = {"a": ["b"], "b": ["c"], "c": []}
    assert capability_graph.detect_cycles(graph) == []


def test_detect_cycles_handles_self_dependency():
    graph = {"a": ["a"]}
    cycles = capability_graph.detect_cycles(graph)
    assert cycles == [["a", "a"]]


# --- Planner integration: real enforcement, not just a standalone check ---


def test_plan_rejects_candidate_with_unresolvable_dependency(registry_dir):
    _publish_inline(
        registry_dir,
        {**BASE, "id": "test.needs.missing", "capabilities": ["test.needs.missing"], "dependencies": ["nothing.published"]},
        "a.yaml",
    )
    trace = planner.plan("test.needs.missing", registry_dir)
    assert trace.chosen is None
    assert "nothing.published" in trace.candidates[0].rejection_reason


def test_plan_selects_candidate_when_dependency_is_published(registry_dir):
    _publish_inline(registry_dir, {**BASE, "id": "dep.tool", "capabilities": ["dep.tool"]}, "dep.yaml")
    _publish_inline(
        registry_dir,
        {**BASE, "id": "test.needs.dep", "capabilities": ["test.needs.dep"], "dependencies": ["dep.tool"]},
        "a.yaml",
    )
    trace = planner.plan("test.needs.dep", registry_dir)
    assert trace.chosen is not None
    assert trace.chosen["id"] == "test.needs.dep"


def test_plan_unaffected_for_capability_with_no_dependencies(registry_dir):
    """Every existing EXAMPLES/ contract declares dependencies: [] — this is
    the regression guard that this feature doesn't change their behavior."""
    _publish_inline(registry_dir, {**BASE, "id": "no.deps.tool", "capabilities": ["no.deps.tool"], "dependencies": []}, "a.yaml")
    trace = planner.plan("no.deps.tool", registry_dir)
    assert trace.chosen is not None

import yaml

from thinkingfabric import registry
from thinkingfabric.registry import _ContractIndex


def test_publish_and_list(registry_dir, github_example_path):
    registry.publish(github_example_path, registry_dir)
    contracts = registry.list_all(registry_dir)
    assert [c["id"] for c in contracts] == ["github.search.code"]


def test_search_hierarchical_prefix_match(populated_registry):
    assert [c["id"] for c in registry.search("github.search", populated_registry)] == ["github.search.code"]
    assert [c["id"] for c in registry.search("github.search.code", populated_registry)] == ["github.search.code"]
    assert registry.search("github.write", populated_registry) == []


def test_empty_query_matches_nothing(populated_registry):
    # neither `cap == ""` nor `cap.startswith(".")` is true for real capability ids
    assert registry.search("", populated_registry) == []


def test_get_exact(populated_registry):
    contract = registry.get("time.convert", registry_dir=populated_registry)
    assert contract is not None
    assert contract["version"] == "1.0.0"


def test_get_missing_returns_none(registry_dir):
    assert registry.get("nothing.here", registry_dir=registry_dir) is None


def test_empty_registry_returns_empty_list(registry_dir):
    assert registry.list_all(registry_dir) == []
    assert registry.search("anything", registry_dir) == []


def test_get_exact_version_filters_among_multiple_versions(registry_dir, tmp_path):
    """get(id, version=...) was never actually exercised with a real version
    filter before — every prior test relied on there being exactly one
    version published. This publishes two and confirms the filter picks the
    specific one asked for, not just whatever sorts last."""
    base = {
        "id": "multi.version.test",
        "publisher": "p",
        "purpose": "x",
        "capabilities": ["multi.version.test"],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
    }
    for v in ["1.0.0", "2.0.0"]:
        path = tmp_path / f"{v}.yaml"
        path.write_text(yaml.safe_dump({**base, "version": v}))
        registry.publish(path, registry_dir)

    assert registry.get("multi.version.test", version="1.0.0", registry_dir=registry_dir)["version"] == "1.0.0"
    assert registry.get("multi.version.test", version="2.0.0", registry_dir=registry_dir)["version"] == "2.0.0"
    assert registry.get("multi.version.test", version="9.9.9", registry_dir=registry_dir) is None
    # no version specified -> latest by version-string sort
    assert registry.get("multi.version.test", registry_dir=registry_dir)["version"] == "2.0.0"


def test_index_self_heals_when_file_added_outside_publish(registry_dir, github_example_path, time_example_path):
    """The README/docstrings claim the index is self-healing if a file shows
    up without going through publish() — this is the first test that actually
    exercises that path rather than just asserting it in a comment."""
    import shutil

    registry.publish(github_example_path, registry_dir)  # index now has 1 entry

    # Drop a second contract file directly into the registry dir, bypassing
    # publish() entirely — the index doesn't know about it yet.
    sneaky_dest = registry_dir / "sneaky.time.convert@1.0.0.yaml"
    shutil.copy(str(time_example_path), str(sneaky_dest))

    contracts = registry.list_all(registry_dir)
    assert len(contracts) == 2
    assert {c["id"] for c in contracts} == {"github.search.code", "time.convert"}


def test_index_self_heals_when_file_removed_outside_publish(registry_dir, github_example_path):
    registry.publish(github_example_path, registry_dir)
    assert len(registry.list_all(registry_dir)) == 1

    # Delete the contract file directly, bypassing any registry API.
    yaml_files = list(registry_dir.glob("*.yaml"))
    assert len(yaml_files) == 1
    yaml_files[0].unlink()

    assert registry.list_all(registry_dir) == []


def test_index_tolerates_a_corrupted_trailing_line(registry_dir, github_example_path):
    """A crash mid-append could leave a torn last line in _index.jsonl —
    confirm replay skips it instead of raising, and that a subsequent
    list_all() still self-heals by reconciling against disk."""
    registry.publish(github_example_path, registry_dir)

    index_path = registry_dir / _ContractIndex.FILENAME
    with index_path.open("a", encoding="utf-8") as f:
        f.write('{"filename": "torn.yaml", "mtime": 1.0, "contract": {incomplete')  # deliberately invalid JSON, no trailing newline

    # Should not raise, and should still return the one real published contract.
    contracts = registry.list_all(registry_dir)
    assert [c["id"] for c in contracts] == ["github.search.code"]

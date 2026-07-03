from thinkingfabric import registry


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

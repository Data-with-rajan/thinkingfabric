import math

import pytest

from thinkingfabric import semantic_search


def test_cosine_similarity_identical_vectors_is_one():
    assert math.isclose(semantic_search.cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]), 1.0)


def test_cosine_similarity_orthogonal_vectors_is_zero():
    assert math.isclose(semantic_search.cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0, abs_tol=1e-9)


def test_cosine_similarity_opposite_vectors_is_negative_one():
    assert math.isclose(semantic_search.cosine_similarity([1.0, 0.0], [-1.0, 0.0]), -1.0)


def test_cosine_similarity_zero_vector_does_not_divide_by_zero():
    assert semantic_search.cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0


def test_capability_text_combines_purpose_and_capabilities():
    contract = {"purpose": "Search source code across GitHub repositories.", "capabilities": ["github.search.code"]}
    text = semantic_search.capability_text(contract)
    assert "Search source code" in text
    assert "github.search.code" in text


def test_capability_text_handles_missing_fields_gracefully():
    assert semantic_search.capability_text({}) == ""


def test_semantic_search_returns_empty_for_empty_registry():
    assert semantic_search.semantic_search("anything", []) == []


class _FakeProvider:
    """A deterministic, dependency-free stand-in for FastEmbedProvider,
    used to test semantic_search()'s ranking/top_k logic in isolation from
    any real embedding model — the real model itself is tested separately
    under the `semantic` marker, since it needs the optional dependency."""

    def __init__(self, vectors_by_text: dict[str, list[float]]):
        self._vectors_by_text = vectors_by_text

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vectors_by_text[t] for t in texts]


def test_semantic_search_ranks_by_similarity_and_respects_top_k():
    contract_a = {"id": "a", "purpose": "alpha"}
    contract_b = {"id": "b", "purpose": "beta"}
    contract_c = {"id": "c", "purpose": "gamma"}
    provider = _FakeProvider(
        {
            "query": [1.0, 0.0],
            "alpha": [1.0, 0.0],  # perfect match
            "beta": [0.0, 1.0],  # orthogonal, worst match
            "gamma": [0.7, 0.7],  # partial match
        }
    )
    results = semantic_search.semantic_search("query", [contract_a, contract_b, contract_c], provider=provider, top_k=2)
    assert [c["id"] for c, _ in results] == ["a", "c"]
    assert results[0][1] > results[1][1]


# --- real embedding model tests: run explicitly (pytest -m semantic), needs the optional extra ---


@pytest.mark.semantic
def test_fastembed_provider_produces_real_semantic_similarity():
    """The actual claim under test: genuine semantic understanding, not
    keyword overlap. A query about reading git commit history must score
    higher against a GitHub search capability's purpose than a
    time-conversion one's, despite sharing zero words with either."""
    provider = semantic_search.FastEmbedProvider()
    query = "Find me a tool that reads git commit history"
    github_purpose = "Search source code across GitHub repositories."
    time_purpose = "Convert a time between IANA timezones."
    vectors = provider.embed([query, github_purpose, time_purpose])
    sim_github = semantic_search.cosine_similarity(vectors[0], vectors[1])
    sim_time = semantic_search.cosine_similarity(vectors[0], vectors[2])
    assert sim_github > sim_time


@pytest.mark.semantic
def test_semantic_search_end_to_end_with_real_examples(github_example_path, time_example_path):
    import yaml

    github_contract = yaml.safe_load(github_example_path.read_text())
    time_contract = yaml.safe_load(time_example_path.read_text())

    results = semantic_search.semantic_search(
        "I need to search code in a repository", [github_contract, time_contract], top_k=2
    )
    assert results[0][0]["id"] == "github.search.code"

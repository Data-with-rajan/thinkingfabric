import os

import pytest

from thinkingfabric import registry
from thinkingfabric.llm_planner import LlmRoutingError, OpenRouterProvider, translate_query

pytestmark = pytest.mark.llm

_HAS_KEY = bool(os.environ.get("OPENROUTER_API_KEY"))
requires_key = pytest.mark.skipif(not _HAS_KEY, reason="OPENROUTER_API_KEY not set — needs a real key, no meaningful fake here")


class _FakeProvider:
    """A test double for the routing/validation logic in translate_query()
    itself — distinct from OpenRouterProvider (the real network client,
    exercised by the `requires_key` tests below). This isn't mocking a
    protocol adapter (the project's "zero mocked MCP/A2A calls" rule): it's
    the only practical way to test how translate_query() reacts to specific
    malformed/hallucinated model outputs on demand, which a real model
    can't be reliably made to produce."""

    def __init__(self, response: str):
        self.response = response

    def complete(self, system: str, user: str) -> str:
        return self.response


@requires_key
def test_translate_query_picks_time_convert_for_a_real_conversion_request(populated_registry):
    contracts = registry.list_all(populated_registry)
    provider = OpenRouterProvider(os.environ["OPENROUTER_API_KEY"], model="openai/gpt-oss-20b:free")
    plan = translate_query("convert 9am UTC to Kolkata time", contracts, provider)
    assert plan.capability_id == "time.convert"
    assert plan.arguments["source_timezone"] == "UTC"
    assert plan.arguments["target_timezone"] == "Asia/Kolkata"


@requires_key
def test_translate_query_returns_none_for_an_unrelated_request(populated_registry):
    contracts = registry.list_all(populated_registry)
    provider = OpenRouterProvider(os.environ["OPENROUTER_API_KEY"], model="openai/gpt-oss-20b:free")
    plan = translate_query("book me a flight to Tokyo", contracts, provider)
    assert plan.capability_id is None


def test_translate_query_rejects_hallucinated_capability_id(populated_registry):
    contracts = registry.list_all(populated_registry)
    provider = _FakeProvider('{"capability_id": "not.a.real.capability", "arguments": {}}')
    with pytest.raises(LlmRoutingError, match="not in the provided catalog"):
        translate_query("anything", contracts, provider)


def test_translate_query_rejects_arguments_that_fail_the_inputs_schema(populated_registry):
    contracts = registry.list_all(populated_registry)
    provider = _FakeProvider('{"capability_id": "time.convert", "arguments": {"source_timezone": 123}}')
    with pytest.raises(LlmRoutingError, match="inputs schema"):
        translate_query("anything", contracts, provider)


def test_translate_query_rejects_non_json_response(populated_registry):
    contracts = registry.list_all(populated_registry)
    provider = _FakeProvider("Sure! I'll help you convert that time.")
    with pytest.raises(LlmRoutingError, match="valid JSON"):
        translate_query("anything", contracts, provider)


def test_translate_query_strips_markdown_code_fences(populated_registry):
    contracts = registry.list_all(populated_registry)
    provider = _FakeProvider(
        '```json\n{"capability_id": "time.convert", '
        '"arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"}}\n```'
    )
    plan = translate_query("anything", contracts, provider)
    assert plan.capability_id == "time.convert"


def test_translate_query_with_no_contracts_raises_clearly():
    provider = _FakeProvider('{"capability_id": null, "arguments": {}}')
    with pytest.raises(LlmRoutingError, match="no published capabilities"):
        translate_query("anything", [], provider)


def test_openrouter_provider_requires_api_key():
    with pytest.raises(ValueError, match="API key is required"):
        OpenRouterProvider("")

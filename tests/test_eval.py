import json
import os
from pathlib import Path

import pytest
import yaml

from thinkingfabric import eval as eval_lib
from thinkingfabric import registry

REPO_ROOT = Path(__file__).resolve().parent.parent
TIME_CONVERT_EVAL_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert.eval.yaml"
ASK_ROUTING_EVAL_EXAMPLE = REPO_ROOT / "EXAMPLES" / "ask-routing.eval.yaml"


def test_bundled_schema_matches_spec_source_of_truth():
    spec_path = REPO_ROOT / "SPEC" / "eval.schema.json"
    assert json.loads(spec_path.read_text()) == eval_lib.load_schema()


def test_valid_eval_suite_passes_schema():
    eval_suite = yaml.safe_load(TIME_CONVERT_EVAL_EXAMPLE.read_text())
    eval_lib.validate_schema(eval_suite)  # should not raise


def test_missing_required_fields_rejected():
    with pytest.raises(eval_lib.EvalSuiteError):
        eval_lib.validate_schema({"eval_id": "x.v1", "version": "1.0.0"})


def test_run_capability_eval_all_cases_pass_for_real(populated_registry):
    eval_suite = yaml.safe_load(TIME_CONVERT_EVAL_EXAMPLE.read_text())
    report = eval_lib.run_capability_eval(eval_suite, populated_registry)
    assert report.total == 3
    assert report.passed == 3
    assert report.pass_rate == 1.0
    assert report.kind == "capability"
    assert report.eval_id == "time.convert.correctness.v1"


def test_run_capability_eval_reports_a_failing_case(populated_registry):
    eval_suite = yaml.safe_load(TIME_CONVERT_EVAL_EXAMPLE.read_text())
    # deliberately wrong expectation: the real conversion won't produce this
    eval_suite["cases"][0]["expect_output_schema"]["properties"]["time_difference"]["const"] = "+99.0h"
    report = eval_lib.run_capability_eval(eval_suite, populated_registry)
    assert report.passed == 2
    assert report.total == 3
    assert report.pass_rate == pytest.approx(2 / 3)
    failing = [c for c in report.case_results if not c.passed]
    assert len(failing) == 1
    assert "output schema mismatch" in failing[0].detail


def test_run_capability_eval_raises_for_unpublished_target(registry_dir):
    eval_suite = {
        "eval_id": "x.v1",
        "version": "1.0.0",
        "kind": "capability",
        "target": {"capability_id": "not.published"},
        "cases": [{"name": "n", "arguments": {}}],
    }
    with pytest.raises(eval_lib.EvalSuiteError, match="matches no published capability"):
        eval_lib.run_capability_eval(eval_suite, registry_dir)


def test_update_quality_benchmarks_writes_real_measured_score(time_example_path, registry_dir):
    from thinkingfabric.contract import load_and_validate

    eval_suite = yaml.safe_load(TIME_CONVERT_EVAL_EXAMPLE.read_text())
    registry.publish(time_example_path, registry_dir)
    report = eval_lib.run_capability_eval(eval_suite, registry_dir)

    updated = eval_lib.update_quality_benchmarks(time_example_path, report)
    entry = next(b for b in updated["quality"]["benchmarks"] if b["name"] == "time.convert.correctness.v1")
    assert entry["score"] == 1.0
    assert entry["n"] == 3

    # doesn't mutate the original file on disk
    original = load_and_validate(time_example_path)
    assert original == yaml.safe_load(time_example_path.read_text())


def test_update_quality_benchmarks_replaces_prior_entry_for_same_eval_id(tmp_path, time_example_path, registry_dir):
    eval_suite = yaml.safe_load(TIME_CONVERT_EVAL_EXAMPLE.read_text())
    registry.publish(time_example_path, registry_dir)
    report = eval_lib.run_capability_eval(eval_suite, registry_dir)

    once = eval_lib.update_quality_benchmarks(time_example_path, report)
    contract_with_prior_entry = tmp_path / "with_prior.capability.yaml"
    contract_with_prior_entry.write_text(yaml.safe_dump(once))

    twice = eval_lib.update_quality_benchmarks(contract_with_prior_entry, report)
    matching = [b for b in twice["quality"]["benchmarks"] if b["name"] == "time.convert.correctness.v1"]
    assert len(matching) == 1  # replaced, not duplicated


class _FakeAskProvider:
    """A test double for translate_query()'s own LLM call — same reasoning
    as tests/test_llm_planner.py's _FakeProvider: the routing/scoring logic
    in run_ask_eval() is what's under test here, not the real model, which
    the requires_key-marked test below exercises separately against the
    live API."""

    def __init__(self, responses: dict):
        self.responses = responses

    def complete(self, system: str, user: str) -> str:
        for query, response in self.responses.items():
            if query in user:
                return response
        raise AssertionError(f"no fake response configured for prompt containing: {user}")


def test_run_ask_eval_scores_a_perfect_router(populated_registry):
    contracts = registry.list_all(populated_registry)
    eval_suite = {
        "eval_id": "ask.fake.v1",
        "version": "1.0.0",
        "kind": "ask",
        "cases": [{"name": "converts_time", "query": "convert time please", "expect_capability_id": "time.convert"}],
    }
    provider = _FakeAskProvider(
        {
            "convert time please": (
                '{"capability_id": "time.convert", '
                '"arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"}}'
            )
        }
    )
    report = eval_lib.run_ask_eval(eval_suite, contracts, provider)
    assert report.total == 1
    assert report.passed == 1
    assert report.kind == "ask"


def test_run_ask_eval_reports_a_wrong_choice_as_a_failure(populated_registry):
    contracts = registry.list_all(populated_registry)
    eval_suite = {
        "eval_id": "ask.fake.v1",
        "version": "1.0.0",
        "kind": "ask",
        "cases": [{"name": "converts_time", "query": "convert time please", "expect_capability_id": "time.convert"}],
    }
    provider = _FakeAskProvider({"convert time please": '{"capability_id": "github.search.code", "arguments": {"q": "x"}}'})
    report = eval_lib.run_ask_eval(eval_suite, contracts, provider)
    assert report.passed == 0
    assert "expected capability_id" in report.case_results[0].detail


def test_run_ask_eval_checks_expect_arguments_subset(populated_registry):
    contracts = registry.list_all(populated_registry)
    eval_suite = {
        "eval_id": "ask.fake.v1",
        "version": "1.0.0",
        "kind": "ask",
        "cases": [
            {
                "name": "wrong_target",
                "query": "convert to kolkata",
                "expect_capability_id": "time.convert",
                "expect_arguments": {"target_timezone": "Asia/Kolkata"},
            }
        ],
    }
    provider = _FakeAskProvider(
        {
            "convert to kolkata": (
                '{"capability_id": "time.convert", '
                '"arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"}}'
            )
        }
    )
    report = eval_lib.run_ask_eval(eval_suite, contracts, provider)
    assert report.passed == 0
    assert "argument mismatch" in report.case_results[0].detail


_HAS_KEY = bool(os.environ.get("OPENROUTER_API_KEY"))
requires_key = pytest.mark.skipif(not _HAS_KEY, reason="OPENROUTER_API_KEY not set — needs a real key, no meaningful fake here")


@pytest.mark.llm
@requires_key
def test_run_ask_eval_against_the_real_openrouter_api(populated_registry):
    from thinkingfabric.llm_planner import OpenRouterProvider

    eval_suite = yaml.safe_load(ASK_ROUTING_EVAL_EXAMPLE.read_text())
    contracts = registry.list_all(populated_registry)
    provider = OpenRouterProvider(os.environ["OPENROUTER_API_KEY"], model="openai/gpt-oss-20b:free")
    report = eval_lib.run_ask_eval(eval_suite, contracts, provider)
    assert report.total == 3
    assert report.passed == report.total

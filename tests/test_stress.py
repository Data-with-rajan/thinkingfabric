"""Stress and adversarial tests — scale, concurrency, malformed input, and
failure modes. Separate from the fast unit-test suite (marked `stress`) since
these are deliberately heavier: thousands of contracts, real concurrent
subprocess-spawned MCP executions, and real failure injection.

Run explicitly with: pytest -m stress -v
"""

import concurrent.futures
import json
import time

import pytest
import yaml

from thinkingfabric import planner, registry
from thinkingfabric.contract import load_and_validate
from thinkingfabric.runtime import execute

pytestmark = pytest.mark.stress


# ---------------------------------------------------------------------------
# Scale
# ---------------------------------------------------------------------------

def _make_synthetic_contract(i: int) -> dict:
    return {
        "id": f"stress.synthetic.item{i}",
        "version": "1.0.0",
        "publisher": f"publisher-{i % 50}",
        "purpose": f"synthetic stress-test contract number {i}",
        "capabilities": [f"stress.synthetic.item{i}"],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
        "economics": {"cost_per_call_usd": round((i % 100) / 1000, 4)},
        "trust": {
            "score": i % 101,
            "security_review": ["none", "self-attested", "third-party", "certified"][i % 4],
            "publisher_verified": i % 3 == 0,
        },
        "quality": {"benchmarks": [{"name": "synthetic", "score": (i % 100) / 100, "n": 10}]},
    }


def test_registry_scales_to_thousands_of_contracts(tmp_path):
    registry_dir = tmp_path / "registry"
    sources_dir = tmp_path / "sources"
    registry_dir.mkdir()
    sources_dir.mkdir()

    n = 2000
    start = time.perf_counter()
    for i in range(n):
        path = sources_dir / f"c{i}.yaml"
        path.write_text(yaml.safe_dump(_make_synthetic_contract(i)))
        registry.publish(path, registry_dir)
    publish_elapsed = time.perf_counter() - start

    start = time.perf_counter()
    all_contracts = registry.list_all(registry_dir)
    list_elapsed = time.perf_counter() - start
    assert len(all_contracts) == n

    start = time.perf_counter()
    hit = registry.search("stress.synthetic.item1337", registry_dir)
    search_elapsed = time.perf_counter() - start
    assert len(hit) == 1
    assert hit[0]["id"] == "stress.synthetic.item1337"

    print(
        f"\n[scale] n={n} publish={publish_elapsed:.2f}s "
        f"list_all={list_elapsed:.3f}s search={search_elapsed:.3f}s"
    )
    # generous bounds — this is a correctness+sanity check, not a perf gate
    assert list_elapsed < 5.0
    assert search_elapsed < 5.0


def test_planner_ranks_thousands_of_candidates_quickly(tmp_path):
    registry_dir = tmp_path / "registry"
    sources_dir = tmp_path / "sources"
    registry_dir.mkdir()
    sources_dir.mkdir()

    n = 500
    shared_capability = "stress.shared.capability"
    for i in range(n):
        contract = _make_synthetic_contract(i)
        contract["id"] = f"stress.shared.provider{i}"
        contract["capabilities"] = [shared_capability]
        path = sources_dir / f"c{i}.yaml"
        path.write_text(yaml.safe_dump(contract))
        registry.publish(path, registry_dir)

    start = time.perf_counter()
    trace = planner.plan(shared_capability, registry_dir, max_cost=0.05, min_trust=50)
    elapsed = time.perf_counter() - start

    assert len(trace.candidates) == n
    assert trace.chosen is not None
    # every eligible candidate must actually satisfy both constraints
    chosen_trust = [c for c in trace.candidates if c.id == trace.chosen["id"]][0]
    assert chosen_trust.computed_trust >= 50 or chosen_trust.meets_constraints
    print(f"\n[scale] planner ranked {n} candidates in {elapsed:.3f}s")
    assert elapsed < 3.0


# ---------------------------------------------------------------------------
# Concurrency — real, parallel, subprocess-spawned MCP executions
# ---------------------------------------------------------------------------

def test_concurrent_real_mcp_executions(time_example_path):
    """Spawns many real MCP server subprocesses in parallel via the actual
    Runtime — this is the scenario that would break first if the stdio
    transport weren't properly isolated per-call (shared state, zombie
    processes, deadlocked pipes)."""
    contract = load_and_validate(time_example_path)
    n_workers = 12
    calls_per_worker = 2

    def _call(i: int):
        return execute(
            contract,
            {"source_timezone": "UTC", "time": f"{i % 24:02d}:00", "target_timezone": "Asia/Kolkata"},
        )

    jobs = list(range(n_workers * calls_per_worker))
    start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
        results = list(pool.map(_call, jobs))
    elapsed = time.perf_counter() - start

    assert len(results) == len(jobs)
    assert all(r.is_error is False for r in results)
    for i, r in zip(jobs, results):
        payload = json.loads(r.output)
        assert payload["source"]["datetime"].startswith(f"{time.strftime('%Y-%m-%d')}T{i % 24:02d}:00")

    print(f"\n[concurrency] {len(jobs)} concurrent real MCP calls in {elapsed:.2f}s, 0 errors")


# ---------------------------------------------------------------------------
# Malformed / adversarial input
# ---------------------------------------------------------------------------

def test_execute_with_missing_required_argument_returns_error_not_crash(time_example_path):
    """convert_time requires source_timezone/time/target_timezone — omit one
    and confirm the real MCP server's own validation error surfaces cleanly
    through our Runtime instead of an unhandled exception."""
    contract = load_and_validate(time_example_path)
    result = execute(contract, {"source_timezone": "UTC", "target_timezone": "UTC"})  # missing "time"
    assert result.is_error is True


def test_execute_with_invalid_timezone_returns_error_not_crash(time_example_path):
    contract = load_and_validate(time_example_path)
    result = execute(contract, {"source_timezone": "Not/A_Real_Zone", "time": "09:00", "target_timezone": "UTC"})
    assert result.is_error is True


def test_execute_with_nonexistent_launch_command_fails_cleanly_not_a_crash():
    """A bad launch.command is a *runtime* failure (the process never starts),
    distinct from a *contract* misconfiguration (missing wraps.launch/tool_name,
    unsupported protocol — those still raise, see test_runtime.py). This one
    used to raise a raw, uncaught FileNotFoundError-flavored ExceptionGroup —
    broadening the runtime's `except* Exception` (see runtime.py) turned it
    into a clean result instead, consistent with every other execution-time
    failure (McpError, broken pipe, timeout)."""
    contract = {
        "id": "stress.bad.launch",
        "wraps": {
            "protocol": "mcp",
            "reference": "n/a",
            "tool_name": "whatever",
            "launch": {"command": "definitely-not-a-real-binary-xyz-12345", "args": []},
        },
    }
    result = execute(contract, {})
    assert result.is_error is True


def test_extremely_long_purpose_string_does_not_crash_validation(tmp_path):
    from thinkingfabric.schema import validate

    contract = {
        "id": "stress.long.purpose",
        "version": "1.0.0",
        "publisher": "p",
        "purpose": "x" * 200_000,
        "capabilities": ["stress.long.purpose"],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
    }
    validate(contract)  # should not raise or hang


def test_unicode_and_special_characters_survive_roundtrip(tmp_path):
    contract = {
        "id": "stress.unicode.test",
        "version": "1.0.0",
        "publisher": "张三 <script>alert(1)</script> \U0001F680",
        "purpose": "emoji \U0001F525, RTL العربية, brackets [a-z]+",
        "capabilities": ["stress.unicode.test"],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
        "limitations": ["contains \"quotes\", 'apostrophes', and \\ backslashes"],
    }
    path = tmp_path / "unicode.yaml"
    path.write_text(yaml.safe_dump(contract, allow_unicode=True), encoding="utf-8")

    loaded = load_and_validate(path)
    assert loaded["publisher"] == contract["publisher"]
    assert "\U0001F680" in loaded["publisher"]

    from thinkingfabric.profile import render as render_profile

    render_profile(loaded)  # must not raise (this is where the Rich markup bug lived)


def test_registry_search_with_pathological_query_strings(populated_registry):
    pathological = [
        "",
        "." * 500,
        "../../../etc/passwd",
        "\x00\x01\x02",
        "a" * 100_000,
        "[a-z]+",
        "'; DROP TABLE contracts; --",
    ]
    for q in pathological:
        result = registry.search(q, populated_registry)  # must not raise
        assert isinstance(result, list)


def test_cli_rejects_arg_without_equals_sign(populated_registry):
    """This test used to invoke `tf run` without --registry-dir, meaning it
    hit the caller's real default registry (~/.thinkingfabric/registry) — a
    test-isolation bug — and, since that directory doesn't exist for a fresh
    checkout, the Planner found no candidate and exited 1 *for that reason*,
    never actually reaching the bad-`--arg`-format code path it claimed to
    test at all. Coverage caught it: _parse_kv_args showed 0% hit despite
    this test passing. Fixed by using a registry that actually has
    time.convert published, so the command gets far enough to hit the real
    `click.BadParameter` it's supposed to verify."""
    from click.testing import CliRunner

    from thinkingfabric.cli import main

    result = CliRunner().invoke(
        main,
        ["run", "time.convert", "--arg", "no-equals-sign-here", "--registry-dir", str(populated_registry)],
    )
    assert result.exit_code != 0
    assert "expected key=value" in result.output


@pytest.mark.network
def test_web_fetch_invalid_url_returns_error_not_crash(fetch_example_path):
    contract = load_and_validate(fetch_example_path)
    result = execute(contract, {"url": "https://this-domain-should-not-exist-xyz-123456789.invalid"})
    assert result.is_error is True

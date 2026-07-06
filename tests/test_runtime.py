"""Real, end-to-end tests: these actually spawn a real, officially published
MCP reference server as a subprocess and speak real MCP stdio JSON-RPC to it
via the official `mcp` SDK — no mocking, nothing custom-built for this repo.

`time.convert` (mcp-server-time) needs no network and no credentials, so it's
used for anything that must run reliably. `web.fetch` (mcp-server-fetch)
needs real network access and is marked accordingly.
"""

import json
import sys
import time

import pytest

from thinkingfabric.contract import load_and_validate
from thinkingfabric.runtime import RuntimeError_, execute, execute_batch


def test_execute_time_convert_returns_real_conversion(time_example_path):
    contract = load_and_validate(time_example_path)
    result = execute(contract, {"source_timezone": "UTC", "time": "12:00", "target_timezone": "Asia/Kolkata"})
    assert result.is_error is False
    payload = json.loads(result.output)
    assert payload["source"]["timezone"] == "UTC"
    assert payload["target"]["timezone"] == "Asia/Kolkata"
    assert payload["time_difference"] == "+5.5h"


def test_execute_records_positive_latency(time_example_path):
    contract = load_and_validate(time_example_path)
    result = execute(contract, {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})
    assert result.latency_ms > 0


def test_execute_without_launch_spec_raises_clear_error():
    contract = {
        "id": "no.launch",
        "wraps": {"protocol": "mcp", "reference": "somewhere"},
    }
    try:
        execute(contract, {})
        assert False, "expected RuntimeError_"
    except RuntimeError_ as e:
        assert "wraps.launch" in str(e)


@pytest.mark.security
def test_execute_with_generous_resource_limits_still_succeeds(time_example_path):
    """A resource limit generous enough to never matter must not interfere
    with a normal, successful call — proving wraps.resource_limits is wired
    through the real Runtime, not just tested in isolation in
    tests/test_sandbox.py, without accidentally breaking the golden path."""
    contract = load_and_validate(time_example_path)
    contract["wraps"]["resource_limits"] = {"max_memory_mb": 512, "max_cpu_seconds": 30}
    result = execute(contract, {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})
    assert result.is_error is False


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows uses a structurally different mechanism (Job Objects, applied post-handshake) "
    "tested directly in tests/test_sandbox.py rather than through this end-to-end path",
)
@pytest.mark.security
def test_execute_with_unreasonably_tight_memory_limit_fails_cleanly(time_example_path):
    """Real enforcement through the actual Runtime, not just sandbox.py in
    isolation: a memory ceiling far below what mcp-server-time (a real
    Python process) needs just to start must cause the connection to fail,
    surfaced as a clean is_error result — not a crash, not a silent no-op.
    On Linux this is `ulimit -v` killing the process before it can even
    start; on macOS (where `ulimit -v` is applied but not reliably enforced
    by XNU — see sandbox.py's module docstring) this is instead the real
    RSS-polling watchdog (`sandbox.watch_memory_macos`, wired into
    McpStdioAdapter.execute_batch) killing it once it exceeds budget."""
    contract = load_and_validate(time_example_path)
    contract["wraps"]["resource_limits"] = {"max_memory_mb": 8}
    result = execute(contract, {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"}, timeout_s=15)
    assert result.is_error is True


def test_execute_batch_reuses_one_connection_and_is_faster(time_example_path):
    """The actual claim under test isn't "N results come back correct" (that's
    covered elsewhere) — it's that execute_batch() is meaningfully faster
    than calling execute() N times, which is only true if it's genuinely
    reusing one connection instead of spawning N subprocesses."""
    contract = load_and_validate(time_example_path)
    arguments = {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"}
    n = 5

    start = time.perf_counter()
    for _ in range(n):
        assert execute(contract, arguments).is_error is False
    separate_elapsed = time.perf_counter() - start

    start = time.perf_counter()
    batch_results = execute_batch(contract, [arguments] * n)
    batch_elapsed = time.perf_counter() - start

    assert len(batch_results) == n
    assert all(r.is_error is False for r in batch_results)
    for r in batch_results:
        payload = json.loads(r.output)
        assert payload["source"]["timezone"] == "UTC"

    # one subprocess spawn total vs n spawns should be substantially faster —
    # generous margin (not a tight perf assertion) to avoid CI flakiness,
    # but loose "batch isn't even faster at all" would mean reuse isn't real
    assert batch_elapsed < separate_elapsed * 0.7
    print(f"\n[batch reuse] separate={separate_elapsed:.2f}s batch={batch_elapsed:.2f}s for n={n}")


def test_execute_batch_bad_launch_command_returns_errors_for_every_call():
    """Connection-level failure (process never starts) must still produce
    one ExecutionResult per requested call, not raise and not just return
    fewer results than asked for."""
    contract = {
        "id": "batch.bad.launch",
        "wraps": {
            "protocol": "mcp",
            "reference": "n/a",
            "tool_name": "whatever",
            "launch": {"command": "definitely-not-a-real-binary-xyz-12345", "args": []},
        },
    }
    results = execute_batch(contract, [{}, {}, {}])
    assert len(results) == 3
    assert all(r.is_error for r in results)


def test_execute_native_capability_raises_clear_error():
    contract = {"id": "native.thing", "wraps": {"protocol": "native", "reference": "n/a"}}
    try:
        execute(contract, {})
        assert False, "expected RuntimeError_"
    except RuntimeError_ as e:
        assert "wraps.protocol" in str(e)


@pytest.mark.network
def test_execute_web_fetch_against_a_real_url(fetch_example_path):
    """Assert on structure, not exact page wording — CI caught this for
    real: example.com's page text differs slightly from what was seen
    testing locally (tightened wording around "for use in ... examples"),
    which failed a brittle `"Example Domain" in result.output` assertion
    even though the fetch itself worked correctly (is_error=False, real
    markdown content came back). The content of a page this repo doesn't
    control can drift; the fetch actually working shouldn't be contingent
    on it never doing so."""
    contract = load_and_validate(fetch_example_path)
    result = execute(contract, {"url": "https://example.com", "max_length": 500})
    assert result.is_error is False
    assert isinstance(result.output, str)
    assert len(result.output) > 20
    assert "example.com" in result.output.lower()


@pytest.mark.network
def test_execute_github_search_without_token_fails_cleanly_not_a_crash(github_example_path):
    """No GITHUB_PERSONAL_ACCESS_TOKEN is available in CI/this environment, so
    this can't assert a successful search — but it locks in two real bugs
    found by actually running this contract against the live npx-launched
    server: the input field is `q` (an earlier draft had `query`, which the
    live server rejected with a real McpError), and an upstream McpError
    (here: an auth failure) must surface as ExecutionResult(is_error=True),
    not propagate as a raw ExceptionGroup and crash the caller."""
    contract = load_and_validate(github_example_path)
    result = execute(contract, {"q": "search_code"})
    assert result.is_error is True
    assert "authentication" in result.output.lower()


@pytest.mark.network
def test_execute_passes_through_shell_env_to_wrapped_server(monkeypatch, github_example_path):
    """Regression guard for a real bug: StdioServerParameters defaults to a
    restricted env allowlist that excludes GITHUB_PERSONAL_ACCESS_TOKEN, so a
    token set in the caller's shell silently never reached the wrapped
    process until runtime.py explicitly passed env=os.environ through. An
    invalid token changes the live server's real error from "Requires
    authentication" to "Bad credentials" — proof the value actually arrived."""
    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_dummy_invalid_token_xyz")
    contract = load_and_validate(github_example_path)
    result = execute(contract, {"q": "search_code"})
    assert result.is_error is True
    assert "bad credentials" in result.output.lower()

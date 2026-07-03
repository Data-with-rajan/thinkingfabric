"""Real, end-to-end tests: these actually spawn a real, officially published
MCP reference server as a subprocess and speak real MCP stdio JSON-RPC to it
via the official `mcp` SDK — no mocking, nothing custom-built for this repo.

`time.convert` (mcp-server-time) needs no network and no credentials, so it's
used for anything that must run reliably. `web.fetch` (mcp-server-fetch)
needs real network access and is marked accordingly.
"""

import json

import pytest

from thinkingfabric.contract import load_and_validate
from thinkingfabric.runtime import RuntimeError_, execute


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

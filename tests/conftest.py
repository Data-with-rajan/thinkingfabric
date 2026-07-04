from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GITHUB_EXAMPLE = REPO_ROOT / "EXAMPLES" / "github-search-code.capability.yaml"
TIME_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert.capability.yaml"
FETCH_EXAMPLE = REPO_ROOT / "EXAMPLES" / "web-fetch.capability.yaml"
RESEARCH_AGENT_BEHAVIOR_EXAMPLE = REPO_ROOT / "EXAMPLES" / "research-agent.behavior.yaml"
TIME_CONVERT_RUN_EXECUTION_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert-run.execution.yaml"


@pytest.fixture
def github_example_path() -> Path:
    return GITHUB_EXAMPLE


@pytest.fixture
def time_example_path() -> Path:
    """Wraps the real, officially published `mcp-server-time` — zero network,
    zero credentials, so this is the fixture used for anything that needs to
    run reliably (including stress tests)."""
    return TIME_EXAMPLE


@pytest.fixture
def fetch_example_path() -> Path:
    """Wraps the real, officially published `mcp-server-fetch` — needs network
    but no credentials. Used only by tests explicitly marked `network`."""
    return FETCH_EXAMPLE


@pytest.fixture
def research_agent_behavior_path() -> Path:
    """Allows exactly time.convert + github.search.code — matches what
    `populated_registry` publishes, and is deliberately risk_level: medium
    (the honest minimum for allowing github.search.code's implied-medium
    permissions), so it round-trips cleanly against that fixture."""
    return RESEARCH_AGENT_BEHAVIOR_EXAMPLE


@pytest.fixture
def time_convert_run_execution_path() -> Path:
    """Targets time.convert directly with a JSON Schema its real output
    must satisfy — matches what `populated_registry` publishes."""
    return TIME_CONVERT_RUN_EXECUTION_EXAMPLE


@pytest.fixture
def registry_dir(tmp_path: Path) -> Path:
    """An empty registry directory, separate from any source example files —
    a real bug during manual testing came from accidentally publishing into
    the same directory the source YAML lived in, polluting registry.search()."""
    d = tmp_path / "registry"
    d.mkdir()
    return d


@pytest.fixture
def populated_registry(registry_dir: Path) -> Path:
    from thinkingfabric import registry

    registry.publish(GITHUB_EXAMPLE, registry_dir)
    registry.publish(TIME_EXAMPLE, registry_dir)
    return registry_dir
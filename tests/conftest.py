from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GITHUB_EXAMPLE = REPO_ROOT / "EXAMPLES" / "github-search-code.capability.yaml"
TIME_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert.capability.yaml"
FETCH_EXAMPLE = REPO_ROOT / "EXAMPLES" / "web-fetch.capability.yaml"
RESEARCH_AGENT_BEHAVIOR_EXAMPLE = REPO_ROOT / "EXAMPLES" / "research-agent.behavior.yaml"
RESEARCH_AGENT_DELEGATE_BEHAVIOR_EXAMPLE = REPO_ROOT / "EXAMPLES" / "research-agent-delegate.behavior.yaml"
TIME_CONVERT_RUN_EXECUTION_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert-run.execution.yaml"
GIT_STATUS_EXAMPLE = REPO_ROOT / "EXAMPLES" / "git-status.capability.yaml"
GIT_LOG_EXAMPLE = REPO_ROOT / "EXAMPLES" / "git-log.capability.yaml"
TIME_RELAY_SWARM_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-relay.swarm.yaml"
TIME_CONVERT_EVAL_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert.eval.yaml"
ASK_ROUTING_EVAL_EXAMPLE = REPO_ROOT / "EXAMPLES" / "ask-routing.eval.yaml"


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
def research_agent_delegate_behavior_path() -> Path:
    """Delegates from research-agent.behavior.yaml in the same directory —
    narrows tools.allowed_capabilities to just time.convert and
    execution.allowed_permissions to none, both genuine subsets of the
    parent's."""
    return RESEARCH_AGENT_DELEGATE_BEHAVIOR_EXAMPLE


@pytest.fixture
def time_convert_run_execution_path() -> Path:
    """Targets time.convert directly with a JSON Schema its real output
    must satisfy — matches what `populated_registry` publishes."""
    return TIME_CONVERT_RUN_EXECUTION_EXAMPLE


@pytest.fixture
def git_status_example_path() -> Path:
    """Wraps the real, officially published `mcp-server-git` — zero network,
    zero credentials, and needs no fixed launch-time repo path (unlike
    time-convert's --local-timezone): every tool call takes repo_path as a
    per-call argument instead, confirmed by connecting live and inspecting
    the real tool schema before writing this contract."""
    return GIT_STATUS_EXAMPLE


@pytest.fixture
def git_log_example_path() -> Path:
    return GIT_LOG_EXAMPLE


@pytest.fixture
def git_registry(registry_dir: Path):
    """Separate from populated_registry (which several Behavior/Execution
    Contract fixtures depend on having exactly time.convert + github.search.code)
    to avoid coupling unrelated test concerns together."""
    from thinkingfabric import registry

    registry.publish(GIT_STATUS_EXAMPLE, registry_dir)
    registry.publish(GIT_LOG_EXAMPLE, registry_dir)
    return registry_dir


@pytest.fixture
def time_relay_swarm_path() -> Path:
    """A two-step pipeline where the second step's argument comes from the
    first step's real output — matches what `populated_registry` publishes
    (both agents' Behavior Contract allows time.convert)."""
    return TIME_RELAY_SWARM_EXAMPLE


@pytest.fixture
def time_convert_eval_path() -> Path:
    """kind: capability — real correctness checks for time.convert, matches
    what `populated_registry` publishes."""
    return TIME_CONVERT_EVAL_EXAMPLE


@pytest.fixture
def ask_routing_eval_path() -> Path:
    """kind: ask — real routing-accuracy checks across time.convert and
    github.search.code, matches what `populated_registry` publishes."""
    return ASK_ROUTING_EVAL_EXAMPLE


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
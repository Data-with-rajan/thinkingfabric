"""Real, end-to-end tests for the Intelligence Fabric's first slice:
registry_server.RegistryServer (a real HTTP server, in-process ThreadingHTTPServer,
no subprocess needed) and registry_remote.RemoteRegistry (a real HTTP client,
stdlib urllib). Zero mocks — every test here makes a genuine HTTP round trip
to a genuinely running server."""

from pathlib import Path

import pytest

from thinkingfabric import planner, registry, runtime
from thinkingfabric.registry_remote import RegistryConnectionError, RemoteRegistry
from thinkingfabric.registry_server import RegistryServer
from thinkingfabric.schema import ContractValidationError

REPO_ROOT = Path(__file__).resolve().parent.parent
TIME_EXAMPLE = REPO_ROOT / "EXAMPLES" / "time-convert.capability.yaml"
GITHUB_EXAMPLE = REPO_ROOT / "EXAMPLES" / "github-search-code.capability.yaml"


@pytest.fixture
def running_server(tmp_path):
    """port=0 lets the OS pick a free ephemeral port — no fixed-port
    collisions between parallel test runs."""
    server = RegistryServer(registry_dir=tmp_path / "server-storage", port=0)
    server.start()
    try:
        yield server
    finally:
        server.stop()


def test_publish_list_search_get_round_trip(running_server):
    client = RemoteRegistry(running_server.url)

    key = client.publish(TIME_EXAMPLE)
    assert key == "time.convert@1.0.0"

    all_contracts = client.list_all()
    assert [c["id"] for c in all_contracts] == ["time.convert"]

    found = client.search("time.convert")
    assert len(found) == 1
    assert found[0]["id"] == "time.convert"

    fetched = client.get("time.convert")
    assert fetched["version"] == "1.0.0"

    assert client.get("nothing.published") is None


def test_search_supports_dot_hierarchy_prefix_matching(running_server):
    client = RemoteRegistry(running_server.url)
    client.publish(GITHUB_EXAMPLE)
    found = client.search("github.search")
    assert len(found) == 1
    assert found[0]["id"] == "github.search.code"


def test_publish_invalid_contract_returns_client_side_validation_error(running_server, tmp_path):
    import yaml

    client = RemoteRegistry(running_server.url)
    bad = tmp_path / "bad.capability.yaml"
    bad.write_text(yaml.safe_dump({"id": "BAD ID", "version": "x"}))
    with pytest.raises(ContractValidationError):
        client.publish(bad)


def test_server_side_storage_is_a_real_local_file_registry(running_server, tmp_path):
    """Proves registry_server.py isn't a separate storage mechanism —
    contracts published through the HTTP API land in the exact same
    LocalFileRegistry directory format a purely-local user would get."""
    client = RemoteRegistry(running_server.url)
    client.publish(TIME_EXAMPLE)

    local_view = registry.LocalFileRegistry(running_server._backend.registry_dir)
    assert [c["id"] for c in local_view.list_all()] == ["time.convert"]


def test_remote_registry_rejects_non_http_schemes():
    """A real gap bandit's B310 caught: urlopen() will happily open a
    file:// URL too, which would turn a caller-supplied --registry-url into
    an arbitrary local file read. Scheme-checked at construction instead of
    silencing the linter."""
    with pytest.raises(ValueError, match="http"):
        RemoteRegistry("file:///etc/passwd")


def test_remote_registry_raises_connection_error_for_unreachable_server():
    client = RemoteRegistry("http://127.0.0.1:1", timeout_s=1.0)
    with pytest.raises(RegistryConnectionError):
        client.list_all()


def test_planner_plan_against_a_real_remote_registry_backend(running_server):
    """The actual point of this slice: planner.plan() picking a winner by
    talking to a RemoteRegistry, not a hardcoded LocalFileRegistry — proves
    the RegistryBackend abstraction is genuinely swappable end to end."""
    client = RemoteRegistry(running_server.url)
    client.publish(TIME_EXAMPLE)

    trace = planner.plan("time.convert", registry_backend=client)
    assert trace.chosen is not None
    assert trace.chosen["id"] == "time.convert"


def test_full_federated_execution_plan_then_run_against_remote_registry(running_server):
    """End to end: publish to a real HTTP registry server, plan against it,
    then actually execute the chosen capability via real MCP stdio — the
    concrete "Planner -> Registry (now remote) -> Runtime" flow the
    Intelligence Fabric diagram describes, not just a CRUD round trip."""
    client = RemoteRegistry(running_server.url)
    client.publish(TIME_EXAMPLE)

    trace = planner.plan("time.convert", registry_backend=client, min_trust=1)
    assert trace.chosen is not None

    result = runtime.execute(trace.chosen, {"source_timezone": "UTC", "time": "09:00", "target_timezone": "UTC"})
    assert not result.is_error
    assert "source" in str(result.output)

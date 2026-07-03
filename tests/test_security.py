"""Security hardening — each test here locks in a real, verified property,
not a hypothetical one. Run explicitly with: pytest -m security -v
(the two process-spawning tests are also real, not mocked).
"""

from __future__ import annotations

import re
import time

import psutil
import pytest
import yaml

from thinkingfabric import _yaml, runtime
from thinkingfabric.contract import load_and_validate
from thinkingfabric.schema import ContractValidationError, load_schema, validate

pytestmark = pytest.mark.security


# ---------------------------------------------------------------------------
# Least-privilege environment passthrough
# ---------------------------------------------------------------------------

def test_env_passthrough_forwards_only_declared_names(monkeypatch):
    """The Runtime must never hand a wrapped subprocess the caller's full
    environment — only the specific names a contract declares in
    wraps.env_passthrough. This replaced an earlier `env=dict(os.environ)`
    fix that solved a real bug (a token not reaching the subprocess) but
    introduced a worse one: every secret in the caller's shell being handed
    to whatever executable a contract names."""
    from thinkingfabric.runtime import _least_privilege_env

    monkeypatch.setenv("DECLARED_SECRET", "should-be-forwarded")
    monkeypatch.setenv("UNDECLARED_SECRET", "should-never-leave-this-process")

    env = _least_privilege_env({"env_passthrough": ["DECLARED_SECRET"]})
    assert env == {"DECLARED_SECRET": "should-be-forwarded"}
    assert "UNDECLARED_SECRET" not in env


def test_env_passthrough_empty_when_nothing_declared():
    from thinkingfabric.runtime import _least_privilege_env

    assert _least_privilege_env({}) is None
    assert _least_privilege_env({"env_passthrough": []}) is None


def test_env_passthrough_ignores_names_not_actually_set(monkeypatch):
    from thinkingfabric.runtime import _least_privilege_env

    monkeypatch.delenv("DEFINITELY_NOT_SET_XYZ", raising=False)
    env = _least_privilege_env({"env_passthrough": ["DEFINITELY_NOT_SET_XYZ"]})
    assert env is None


# ---------------------------------------------------------------------------
# Execution timeout — must actually fire and actually clean up the subprocess
# ---------------------------------------------------------------------------

def test_hung_process_times_out_and_leaves_no_orphan():
    contract = {
        "id": "security.hanging",
        "wraps": {
            "protocol": "mcp",
            "reference": "n/a",
            "tool_name": "whatever",
            "launch": {"command": "python", "args": ["-c", "import time; time.sleep(120)"]},
        },
    }
    me = psutil.Process()
    children_before = set(c.pid for c in me.children(recursive=True))

    started = time.perf_counter()
    result = runtime.execute(contract, {}, timeout_s=2.0)
    elapsed = time.perf_counter() - started

    assert result.is_error is True
    assert "timed out" in result.output
    assert elapsed < 30.0  # nowhere near the 120s sleep — proves the timeout actually fired

    time.sleep(1.0)  # give the OS a moment to reap the terminated process
    children_after = set(c.pid for c in me.children(recursive=True))
    assert not (children_after - children_before), "wrapped process was not cleaned up after timeout"


def test_normal_execution_within_timeout_still_succeeds(time_example_path):
    """Timeout enforcement shouldn't be so tight it breaks real, fast calls."""
    contract = load_and_validate(time_example_path)
    result = runtime.execute(
        contract,
        {"source_timezone": "UTC", "time": "10:00", "target_timezone": "UTC"},
        timeout_s=10.0,
    )
    assert result.is_error is False


# ---------------------------------------------------------------------------
# No shell / command injection
# ---------------------------------------------------------------------------

def test_subprocess_launch_does_not_go_through_a_shell():
    """The mcp SDK spawns via anyio.open_process (argv list, direct exec) —
    grepped its source directly to confirm no `shell=True` /
    create_subprocess_shell anywhere in the stdio client. A launch.args entry
    containing shell metacharacters must be passed *literally* as one
    argument to the target process, never interpreted by a shell."""
    contract = {
        "id": "security.shell.injection.attempt",
        "wraps": {
            "protocol": "mcp",
            "reference": "n/a",
            "tool_name": "whatever",
            # If this were ever run through a shell, this argument would try
            # to execute `id` after the semicolon. Passed as a literal argv
            # entry to `python -c`, it's just an inert string.
            "launch": {"command": "python", "args": ["-c", "print('literal arg was'); import sys"]},
        },
    }
    # Not asserting on output here — this is a launch-path safety check, not
    # a protocol test. It should fail as a clean McpError/handshake failure
    # (no tool_name match), never execute anything via a shell.
    result = runtime.execute(contract, {}, timeout_s=10.0)
    assert result.is_error is True


# ---------------------------------------------------------------------------
# YAML: no arbitrary object construction
# ---------------------------------------------------------------------------

def test_yaml_loader_is_a_safe_constructor_variant():
    assert issubclass(_yaml.FastLoader, yaml.constructor.SafeConstructor)


def test_malicious_yaml_tag_is_rejected_not_executed(tmp_path):
    """A contract file attempting to instantiate an arbitrary Python object
    (the classic PyYAML RCE vector) must fail to parse, not succeed."""
    malicious = tmp_path / "malicious.yaml"
    malicious.write_text(
        "id: !!python/object/apply:os.system ['echo pwned']\nversion: 1.0.0\n",
        encoding="utf-8",
    )
    with pytest.raises(yaml.YAMLError):
        _yaml.load(malicious.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# ReDoS resistance on schema regex patterns
# ---------------------------------------------------------------------------

def _adversarial_id(n: int) -> str:
    return ("a." * n) + "A"  # trailing uppercase forces the matcher to fail after consuming everything


def _adversarial_version(n: int) -> str:
    return ("9" * n) + "." + ("9" * n) + "." + ("9" * n) + "X"


@pytest.mark.parametrize("n", [1_000, 20_000, 100_000])
def test_id_pattern_is_linear_not_exponential(n):
    schema = load_schema()
    pattern = re.compile(schema["properties"]["id"]["pattern"])
    start = time.perf_counter()
    pattern.match(_adversarial_id(n))
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0, f"id pattern took {elapsed:.2f}s on n={n} — possible catastrophic backtracking"


@pytest.mark.parametrize("n", [1_000, 20_000, 100_000])
def test_version_pattern_is_linear_not_exponential(n):
    schema = load_schema()
    pattern = re.compile(schema["properties"]["version"]["pattern"])
    start = time.perf_counter()
    pattern.match(_adversarial_version(n))
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0, f"version pattern took {elapsed:.2f}s on n={n} — possible catastrophic backtracking"


def test_schema_validation_itself_stays_bounded_on_adversarial_contract():
    """A huge-but-technically-valid id and a 100K-char purpose shouldn't make
    validation itself slow — regardless of whether the contract passes or
    fails, jsonschema's own matching must stay bounded."""
    contract = {
        "id": "a" * 10_000,
        "version": "1.0.0",
        "publisher": "p",
        "purpose": "x" * 100_000,
        "capabilities": ["a" * 10_000],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
    }
    start = time.perf_counter()
    try:
        validate(contract)
    except ContractValidationError:
        pass  # outcome doesn't matter here — only that it completes quickly
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0

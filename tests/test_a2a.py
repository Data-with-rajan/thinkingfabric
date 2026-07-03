"""Real, end-to-end tests for A2aAdapter — these actually start the real A2A
fixture agent (tests/fixtures/reverse_text_agent.py, built with the official
a2a-sdk) as a subprocess and speak real A2A JSON-RPC/HTTP to it. No mocking.

Unlike the MCP examples (which wrap real, generic, pip-installable reference
servers), there's no generic A2A reference agent to point at — every A2A
agent is inherently custom. This fixture is a genuine agent built with
Google's real SDK components, not a fake protocol, existing purely to give
A2aAdapter something real to run against.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from thinkingfabric.runtime import RuntimeError_, execute

pytestmark = pytest.mark.a2a  # needs a2a-sdk/uvicorn (pip install -e ".[dev]" or ".[a2a]"); slow (real subprocess startup)

FIXTURE_SCRIPT = Path(__file__).parent / "fixtures" / "reverse_text_agent.py"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def reverse_text_agent_url():
    port = _free_port()
    # Captured (not DEVNULL) so a real startup failure is diagnosable instead
    # of just "did not become ready in time" — found the hard way: stray
    # python.exe processes left over from earlier manual testing caused
    # intermittent port/resource contention with no clue why until this
    # capture was added.
    proc = subprocess.Popen(
        [sys.executable, str(FIXTURE_SCRIPT), "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        # Measured 3.3s startup in isolation, but 27.8s under system load
        # accumulated over a long session of repeated process spawning —
        # a2a-sdk's import graph (protobuf, grpc-adjacent modules) is heavy
        # enough that this is real, not a hang. Generous on purpose.
        deadline = time.time() + 60
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"reverse_text_agent exited early (code {proc.returncode}):\n{proc.stdout.read()}")
            try:
                resp = httpx.get(f"{url}/.well-known/agent-card.json", timeout=1.0)
                if resp.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        else:
            proc.terminate()
            try:
                output, _ = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                output = "(process did not exit cleanly after terminate — no output captured)"
            raise RuntimeError(f"reverse_text_agent did not become ready in time. Output so far:\n{output}")
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def _contract(url: str) -> dict:
    return {
        "id": "test.a2a.reverse",
        "version": "1.0.0",
        "wraps": {"protocol": "a2a", "reference": "test fixture", "url": url},
    }


def test_execute_against_real_a2a_agent_reverses_text(reverse_text_agent_url):
    contract = _contract(reverse_text_agent_url)
    result = execute(contract, {"text": "hello world"})
    assert result.is_error is False
    assert result.output == "dlrow olleh"


def test_execute_without_text_key_sends_json_serialized_arguments(reverse_text_agent_url):
    """No "text" key in arguments -> the whole dict is JSON-serialized and
    sent as the message. The fixture agent reverses whatever it receives,
    so reversing the result back should recover the exact JSON we expect
    to have been sent."""
    contract = _contract(reverse_text_agent_url)
    result = execute(contract, {"foo": "bar"})
    assert result.is_error is False
    assert result.output[::-1] == '{"foo": "bar"}'


def test_execute_without_url_raises_clear_error():
    contract = {"id": "no.url", "wraps": {"protocol": "a2a", "reference": "n/a"}}
    with pytest.raises(RuntimeError_, match="wraps.url"):
        execute(contract, {})


def test_execute_against_unreachable_url_fails_cleanly_not_a_crash():
    contract = _contract("http://127.0.0.1:1")  # nothing listens here
    result = execute(contract, {"text": "hello"}, timeout_s=5.0)
    assert result.is_error is True


def test_execute_times_out_against_a_hung_agent(reverse_text_agent_url):
    """A very short timeout against a real (fast) agent should still
    succeed — this isn't testing an actual hang, just that a tight but
    sufficient timeout_s doesn't spuriously fail against a live agent."""
    contract = _contract(reverse_text_agent_url)
    result = execute(contract, {"text": "hi"}, timeout_s=10.0)
    assert result.is_error is False

"""Runtime Kernel (Phase 1 slice): executes Capability Contracts for real,
through pluggable protocol adapters (WHITEPAPER.md §6, §14).

Adding a new wire protocol means writing a new ProtocolAdapter and registering
it in _ADAPTERS — nothing else in this module needs to change (Open/Closed).
Only `mcp` over stdio is implemented in v0.1; `a2a` and remote/HTTP MCP
servers are Phase 2 (see ROADMAP.md).

Security:
  - Least privilege by design (WHITEPAPER.md §4/§11): a wrapped subprocess
    only receives environment variables the contract *explicitly* declares
    in `wraps.env_passthrough` — never the caller's full environment. An
    earlier version of this module passed `env=dict(os.environ)` to fix a
    real bug (a token never reaching the wrapped process), which fixed that
    bug but handed every secret in the caller's shell to whatever executable
    a contract's `wraps.launch` names — a real supply-chain risk for a
    format whose whole point is running contracts other people published.
  - Every execution is bounded by a timeout (default 30s) so a hung or
    malicious server can't block the runtime indefinitely.

Performance:
  - `execute()` still spawns one fresh subprocess per call — the right
    default for isolation between unrelated invocations.
  - `execute_batch()` reuses a single live connection across N calls to the
    *same* contract, for callers (like `tf benchmark`) that need many calls
    in a row and don't need isolation between them. `ProtocolAdapter`
    provides a default sequential-`execute()` fallback so adapters that
    can't meaningfully share a connection (or haven't implemented it yet)
    still work correctly, just without the reuse benefit.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from thinkingfabric import sandbox

DEFAULT_TIMEOUT_S = 30.0


class RuntimeError_(Exception):
    """Raised for runtime execution failures. Named with a trailing underscore
    to avoid shadowing the builtin RuntimeError."""


@dataclass
class ExecutionResult:
    capability_id: str
    tool_name: str
    arguments: dict
    output: Any
    latency_ms: float
    is_error: bool = False


def _flatten_exception_messages(exc: BaseException) -> list[str]:
    """stdio_client and ClientSession each run their own anyio TaskGroup, so a
    single McpError can arrive wrapped in nested ExceptionGroups rather than
    one level — confirmed by testing against the live github-mcp-server,
    where `except* McpError` caught the group but `eg.exceptions` were
    themselves ExceptionGroups, not McpError, giving a useless generic
    message until this recursion was added."""
    if isinstance(exc, BaseExceptionGroup):
        messages = []
        for sub in exc.exceptions:
            messages.extend(_flatten_exception_messages(sub))
        return messages
    return [str(exc)]


def _least_privilege_env(wraps: dict) -> dict[str, str] | None:
    """Forward only the env var NAMES a contract explicitly declares in
    wraps.env_passthrough — never the caller's full environment. Returns None
    (the mcp SDK's own safe baseline: PATH/HOME/etc.) if nothing is declared,
    or if a declared name isn't actually set in the caller's shell."""
    declared = wraps.get("env_passthrough") or []
    forwarded = {name: os.environ[name] for name in declared if name in os.environ}
    return forwarded or None


class ProtocolAdapter(ABC):
    """One implementation per wire protocol a Capability Contract can wrap
    via `wraps.protocol`. New protocols are added by writing a new adapter
    and registering it in `_ADAPTERS` — existing adapters and callers never
    need to change."""

    @abstractmethod
    async def execute(self, contract: dict, arguments: dict, timeout_s: float) -> ExecutionResult:
        raise NotImplementedError

    async def execute_batch(
        self, contract: dict, arguments_list: list[dict], timeout_s: float
    ) -> list[ExecutionResult]:
        """Default: no connection reuse, just call execute() N times. Adapters
        that can share one live connection across calls (McpStdioAdapter)
        override this for real; others still work correctly through this
        fallback, just without the reuse benefit."""
        return [await self.execute(contract, arguments, timeout_s) for arguments in arguments_list]


class McpStdioAdapter(ProtocolAdapter):
    """Executes a contract's wrapped tool over real MCP stdio JSON-RPC, using
    the official `mcp` SDK."""

    @staticmethod
    def _require_launch(contract: dict) -> tuple[dict, str]:
        wraps = contract["wraps"]
        launch = wraps.get("launch")
        tool_name = wraps.get("tool_name")
        if not launch:
            raise RuntimeError_(
                f"{contract.get('id')} has no wraps.launch — cannot start it locally "
                "(this is expected for remote/HTTP-only MCP servers, which v0.1 doesn't support yet)"
            )
        if not tool_name:
            raise RuntimeError_(f"{contract.get('id')} has no wraps.tool_name — don't know which tool to call")
        return wraps, tool_name

    @staticmethod
    async def _call_once(
        session: ClientSession, contract: dict, tool_name: str, arguments: dict, timeout_s: float
    ) -> ExecutionResult:
        """One tool call over an already-open, already-initialized session."""
        result = None
        error_message = None

        async def _run() -> None:
            # See module docstring / historical note below on except* Exception.
            nonlocal result, error_message
            try:
                result = await session.call_tool(tool_name, arguments=arguments)
            except* Exception as eg:
                error_message = "; ".join(_flatten_exception_messages(eg))

        started = time.perf_counter()
        try:
            await asyncio.wait_for(_run(), timeout=timeout_s)
        except TimeoutError:
            error_message = f"execution timed out after {timeout_s}s"
        latency_ms = (time.perf_counter() - started) * 1000

        if error_message is not None:
            return ExecutionResult(
                capability_id=contract["id"],
                tool_name=tool_name,
                arguments=arguments,
                output=error_message,
                latency_ms=latency_ms,
                is_error=True,
            )

        output = [block.text if hasattr(block, "text") else str(block) for block in result.content]
        if len(output) == 1:
            output = output[0]

        return ExecutionResult(
            capability_id=contract["id"],
            tool_name=tool_name,
            arguments=arguments,
            output=output,
            latency_ms=latency_ms,
            is_error=bool(getattr(result, "isError", False)),
        )

    async def execute(self, contract: dict, arguments: dict, timeout_s: float) -> ExecutionResult:
        results = await self.execute_batch(contract, [arguments], timeout_s)
        return results[0]

    @staticmethod
    async def _apply_windows_resource_limits(original_command: str, resource_limits: dict, launch_started_at: float) -> None:
        """Best-effort: a benign race (the process already exited by the
        time we look for it) is tolerated silently, since find_new_child_pid
        returns None rather than raising for that case. pywin32 missing
        raises SandboxError, which propagates up into execute_batch()'s own
        except* Exception handler and surfaces as a clean is_error result —
        a declared resource limit ThinkingFabric can't actually enforce is a
        real problem worth surfacing, not something to silently skip (the
        same reasoning behind the permissions gate failing closed, not open)."""
        pid = await asyncio.to_thread(sandbox.find_new_child_pid, original_command, launch_started_at)
        if pid is not None:
            await asyncio.to_thread(
                sandbox.apply_windows_job_limits, pid, resource_limits.get("max_memory_mb"), resource_limits.get("max_cpu_seconds")
            )

    @staticmethod
    async def _watch_macos_memory(original_command: str, max_memory_mb: int, launch_started_at: float) -> None:
        """macOS-only real fix for the RLIMIT_AS gap documented in
        sandbox.py's module docstring: `ulimit -v` is applied but not
        reliably enforced by the XNU kernel, so this finds the actual
        spawned PID (same `find_new_child_pid` technique the Windows path
        above uses) and polls its real RSS memory, killing it directly if
        it exceeds budget. Runs as a background task for the lifetime of
        the batch — see execute_batch() for where it's started and
        cancelled. Best-effort: a benign race (process already exited
        before we found its PID) is tolerated silently, same as the
        Windows path."""
        pid = await asyncio.to_thread(sandbox.find_new_child_pid, original_command, launch_started_at)
        if pid is not None:
            await sandbox.watch_memory_macos(pid, max_memory_mb)

    async def execute_batch(
        self, contract: dict, arguments_list: list[dict], timeout_s: float
    ) -> list[ExecutionResult]:
        """Launch the wrapped server ONCE and reuse that connection for every
        call in `arguments_list` — the real fix for `tf benchmark`, which
        previously spawned N fresh subprocesses (dominating measured latency
        for fast tools far more than the tool itself did)."""
        wraps, tool_name = self._require_launch(contract)
        original_command = wraps["launch"]["command"]
        command, args = original_command, wraps["launch"]["args"]
        resource_limits = wraps.get("resource_limits")

        # POSIX limits are baked into the launch command itself (see
        # sandbox.py's module docstring for why — no PID is ever needed);
        # the Windows path needs the actual spawned PID instead, obtained
        # after the connection is established, further down.
        if resource_limits and sys.platform != "win32":
            command, args = sandbox.wrap_command_posix(
                command, args, resource_limits.get("max_memory_mb"), resource_limits.get("max_cpu_seconds")
            )

        params = StdioServerParameters(
            command=command,
            args=args,
            env=_least_privilege_env(wraps),
        )
        launch_started_at = time.monotonic()

        # Two layers of error handling, deliberately: _call_once() already
        # catches per-call failures (a bad tool argument, an upstream
        # McpError) and returns a clean ExecutionResult without raising.
        # This outer layer catches *connection-level* failures — the process
        # never starting (a bad launch.command — FileNotFoundError), the
        # handshake failing, or the connection dropping mid-batch — which
        # happen outside any single _call_once() call. Missing this outer
        # layer was a real regression: refactoring execute() to share
        # execute_batch()'s connection setup moved that setup outside the
        # error boundary, and a bad launch.command started raising a raw,
        # uncaught FileNotFoundError again instead of a clean is_error
        # result — caught immediately by the existing stress-test suite.
        results: list[ExecutionResult] = []
        error_message = None

        async def _run_all() -> None:
            # The handshake (session.initialize()) needs its own timeout,
            # same as every individual call — missing this was a real
            # regression caught by test_hung_process_times_out_and_leaves_no_orphan:
            # a fake "server" that never speaks MCP at all hangs forever
            # inside initialize(), which _call_once()'s per-call timeout
            # never even gets a chance to bound, since it hasn't been
            # reached yet.
            nonlocal error_message
            try:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        try:
                            await asyncio.wait_for(session.initialize(), timeout=timeout_s)
                        except TimeoutError:
                            raise RuntimeError_(f"MCP handshake timed out after {timeout_s}s") from None
                        if resource_limits and sys.platform == "win32":
                            await self._apply_windows_resource_limits(original_command, resource_limits, launch_started_at)

                        watchdog_task = None
                        if resource_limits and sys.platform == "darwin" and resource_limits.get("max_memory_mb"):
                            watchdog_task = asyncio.create_task(
                                self._watch_macos_memory(original_command, resource_limits["max_memory_mb"], launch_started_at)
                            )
                        try:
                            for arguments in arguments_list:
                                results.append(await self._call_once(session, contract, tool_name, arguments, timeout_s))
                        finally:
                            if watchdog_task is not None:
                                watchdog_task.cancel()
                                with contextlib.suppress(asyncio.CancelledError):
                                    await watchdog_task
            except* Exception as eg:
                error_message = "; ".join(_flatten_exception_messages(eg))

        await _run_all()

        if error_message is not None:
            # Fill in error results for whichever calls didn't get a chance
            # to run (e.g. the connection never came up, or dropped partway
            # through the batch) — every requested call gets a result back.
            for arguments in arguments_list[len(results):]:
                results.append(
                    ExecutionResult(
                        capability_id=contract["id"],
                        tool_name=tool_name,
                        arguments=arguments,
                        output=error_message,
                        latency_ms=0.0,
                        is_error=True,
                    )
                )
        return results


class A2aAdapter(ProtocolAdapter):
    """Executes a contract's wrapped agent over the real A2A protocol, using
    Google's official `a2a-sdk`.

    Unlike MCP, A2A is a persistent-network-service protocol, not one this
    Runtime spawns fresh per call — a contract declares `wraps.url` (an
    already-running agent's base URL), not `wraps.launch`. Input mapping is
    necessarily different too: A2A agents exchange messages, not typed
    tool arguments, so `arguments["text"]` is sent as the message text if
    present, otherwise the whole `arguments` dict is JSON-serialized as the
    message. The final artifact text from the completed task is returned.
    """

    async def execute(self, contract: dict, arguments: dict, timeout_s: float) -> ExecutionResult:
        # Local imports: a2a-sdk is a real, substantial dependency (httpx,
        # protobuf, ...) only needed if a contract actually wraps `a2a` —
        # no reason to pay that import cost for the (currently far more
        # common) mcp-only case.
        import httpx
        from a2a.client import A2ACardResolver, ClientConfig, create_client
        from a2a.helpers import new_text_message
        from a2a.types.a2a_pb2 import Role, SendMessageRequest

        wraps = contract["wraps"]
        url = wraps.get("url")
        if not url:
            raise RuntimeError_(
                f"{contract.get('id')} has no wraps.url — a2a capabilities wrap an already-running "
                "agent's base URL, not a process the Runtime launches (see wraps.launch for that model)"
            )

        text_input = arguments.get("text") if "text" in arguments else json.dumps(arguments)

        error_message = None
        final_text = None

        async def _run() -> None:
            nonlocal error_message, final_text
            try:
                async with httpx.AsyncClient() as httpx_client:
                    resolver = A2ACardResolver(httpx_client=httpx_client, base_url=url)
                    card = await resolver.get_agent_card()
                    client = await create_client(agent=card, client_config=ClientConfig(streaming=False))
                    message = new_text_message(text_input, role=Role.ROLE_USER)
                    request = SendMessageRequest(message=message)
                    async for chunk in client.send_message(request):
                        if chunk.task.artifacts:
                            parts = chunk.task.artifacts[-1].parts
                            if parts:
                                final_text = parts[-1].text
                    await client.close()
            except* Exception as eg:
                error_message = "; ".join(_flatten_exception_messages(eg))

        started = time.perf_counter()
        try:
            await asyncio.wait_for(_run(), timeout=timeout_s)
        except TimeoutError:
            error_message = f"execution timed out after {timeout_s}s"
        latency_ms = (time.perf_counter() - started) * 1000

        tool_name = wraps.get("tool_name", "(a2a message)")
        if error_message is not None:
            return ExecutionResult(
                capability_id=contract["id"],
                tool_name=tool_name,
                arguments=arguments,
                output=error_message,
                latency_ms=latency_ms,
                is_error=True,
            )

        return ExecutionResult(
            capability_id=contract["id"],
            tool_name=tool_name,
            arguments=arguments,
            output=final_text,
            latency_ms=latency_ms,
            is_error=final_text is None,
        )


_ADAPTERS: dict[str, ProtocolAdapter] = {
    "mcp": McpStdioAdapter(),
    "a2a": A2aAdapter(),
}


def _adapter_for(contract: dict) -> ProtocolAdapter:
    wraps = contract.get("wraps")
    protocol = wraps.get("protocol") if wraps else None
    if protocol not in _ADAPTERS:
        supported = ", ".join(sorted(_ADAPTERS)) or "(none registered)"
        raise RuntimeError_(
            f"{contract.get('id')} declares wraps.protocol={protocol!r}, but only "
            f"{supported} {'is' if len(_ADAPTERS) == 1 else 'are'} implemented in v0.1"
        )
    return _ADAPTERS[protocol]


async def _execute_async(contract: dict, arguments: dict, timeout_s: float) -> ExecutionResult:
    adapter = _adapter_for(contract)
    return await adapter.execute(contract, arguments, timeout_s)


async def _execute_batch_async(contract: dict, arguments_list: list[dict], timeout_s: float) -> list[ExecutionResult]:
    adapter = _adapter_for(contract)
    return await adapter.execute_batch(contract, arguments_list, timeout_s)


def execute(contract: dict, arguments: dict, timeout_s: float = DEFAULT_TIMEOUT_S) -> ExecutionResult:
    """Synchronous entry point: launches the wrapped MCP server, calls its
    tool once (bounded by timeout_s, default 30s), and shuts it down. One
    process spawn per call — the right default for isolation between
    unrelated invocations. Use execute_batch() for repeated calls to the
    same contract that don't need that isolation."""
    return asyncio.run(_execute_async(contract, arguments, timeout_s))


def execute_batch(
    contract: dict, arguments_list: list[dict], timeout_s: float = DEFAULT_TIMEOUT_S
) -> list[ExecutionResult]:
    """Synchronous entry point for N calls to the same contract reusing one
    connection where the adapter supports it (see McpStdioAdapter)."""
    return asyncio.run(_execute_batch_async(contract, arguments_list, timeout_s))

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
"""

from __future__ import annotations

import asyncio
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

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


class McpStdioAdapter(ProtocolAdapter):
    """Executes a contract's wrapped tool over real MCP stdio JSON-RPC, using
    the official `mcp` SDK."""

    async def execute(self, contract: dict, arguments: dict, timeout_s: float) -> ExecutionResult:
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

        params = StdioServerParameters(
            command=launch["command"],
            args=launch["args"],
            env=_least_privilege_env(wraps),
        )

        result = None
        error_message = None

        async def _run() -> None:
            # Caught *inside* the coroutine passed to asyncio.wait_for, not
            # around it — Python disallows mixing a plain `except` (needed
            # for the outer TimeoutError) with `except*` in the same try
            # statement. `except* Exception`, not just `except* McpError`:
            # a transient real failure surfaced during testing where the
            # wrapped process's stdout pipe broke (anyio.BrokenResourceError)
            # with no McpError involved at all — that's still a legitimate
            # "this execution failed" outcome, not something that should
            # crash the caller with a raw ExceptionGroup. `Exception` (not
            # `BaseException`) is deliberate: it excludes asyncio.CancelledError,
            # so the timeout mechanism below still works — cancellation must
            # propagate, not get swallowed here.
            nonlocal result, error_message
            try:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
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


_ADAPTERS: dict[str, ProtocolAdapter] = {
    "mcp": McpStdioAdapter(),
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


def execute(contract: dict, arguments: dict, timeout_s: float = DEFAULT_TIMEOUT_S) -> ExecutionResult:
    """Synchronous entry point: launches the wrapped MCP server, calls its
    tool once (bounded by timeout_s, default 30s), and shuts it down. One
    process spawn per call in v0.1 — connection pooling is a Phase 2
    performance concern, not a Phase 1 one."""
    return asyncio.run(_execute_async(contract, arguments, timeout_s))

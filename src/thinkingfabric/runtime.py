"""Runtime Kernel (Phase 1 slice): executes an MCP-wrapped Capability Contract
for real over stdio, using the official `mcp` SDK (WHITEPAPER.md §6, §14).

Only the `mcp` stdio transport is implemented in v0.1 — `a2a` and remote/HTTP
MCP servers are out of scope until Phase 2 (see ROADMAP.md).
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError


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


def _require_launch_spec(contract: dict) -> tuple[StdioServerParameters, str]:
    wraps = contract.get("wraps")
    if not wraps or wraps.get("protocol") != "mcp":
        raise RuntimeError_(
            f"{contract.get('id')} does not declare an MCP wraps.protocol — "
            "native (non-wrapped) execution is not implemented in v0.1"
        )
    launch = wraps.get("launch")
    tool_name = wraps.get("tool_name")
    if not launch:
        raise RuntimeError_(
            f"{contract.get('id')} has no wraps.launch — cannot start it locally "
            "(this is expected for remote/HTTP-only MCP servers, which v0.1 doesn't support yet)"
        )
    if not tool_name:
        raise RuntimeError_(f"{contract.get('id')} has no wraps.tool_name — don't know which tool to call")
    # The mcp SDK's default is a security-conscious allowlist (PATH, HOME, ...)
    # that deliberately excludes things like GITHUB_PERSONAL_ACCESS_TOKEN —
    # correct for a hosted service spawning third-party servers, but this is
    # a local single-user CLI wrapping servers the *same user* configured, so
    # withholding their own shell's env from their own subprocess would just
    # silently break credentialed servers. Verified concretely: without this,
    # a real GITHUB_PERSONAL_ACCESS_TOKEN set in the shell never reached the
    # wrapped github-mcp-server process at all.
    params = StdioServerParameters(command=launch["command"], args=launch["args"], env=dict(os.environ))
    return params, tool_name


async def _execute_async(contract: dict, arguments: dict) -> ExecutionResult:
    params, tool_name = _require_launch_spec(contract)
    started = time.perf_counter()

    # MCP-level failures (bad arguments, upstream auth failures, tool-side
    # errors — anything the *server* reports as an McpError) surface through
    # anyio's TaskGroup as an ExceptionGroup, discovered for real while testing
    # this runtime against the live github-mcp-server without credentials:
    # McpError('Authentication Failed: Requires authentication') arrived this
    # way, not as a plain exception. Those are legitimate execution outcomes —
    # report them as ExecutionResult(is_error=True), not an unhandled crash.
    # A missing launch command (FileNotFoundError) is a different, harder
    # failure — a broken contract, not a tool result — so that still propagates.
    result = None
    mcp_error_message = None
    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments=arguments)
    except* McpError as eg:
        # `return`/`break`/`continue` aren't allowed inside an except* block —
        # record the message and build the result after the try/except.
        mcp_error_message = "; ".join(_flatten_exception_messages(eg))

    latency_ms = (time.perf_counter() - started) * 1000

    if mcp_error_message is not None:
        return ExecutionResult(
            capability_id=contract["id"],
            tool_name=tool_name,
            arguments=arguments,
            output=mcp_error_message,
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


def execute(contract: dict, arguments: dict) -> ExecutionResult:
    """Synchronous entry point: launches the wrapped MCP server, calls its
    tool once, and shuts it down. One process spawn per call in v0.1 —
    connection pooling is a Phase 2 performance concern, not a Phase 1 one."""
    return asyncio.run(_execute_async(contract, arguments))

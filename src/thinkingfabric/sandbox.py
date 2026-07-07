"""Resource-limit enforcement for a Capability Contract's wrapped subprocess
(`wraps.resource_limits`) — the scope agreed on after discovering that true
OS-level sandboxing (seccomp, network namespaces) is Linux-only tooling with
no Windows/macOS equivalent, and that building all three properly was a
separate, much larger effort than this pass. See SECURITY.md for the honest
boundary: this stops a runaway or misbehaving process from consuming
unbounded memory/CPU — it does NOT restrict network or filesystem access
(the `permissions` field's selection-time gate, planner.py, is what governs
that instead).

A real constraint discovered while building this, not assumed: the `mcp`
SDK's `stdio_client()` spawns the child process internally and never
exposes its PID through the public API — `_create_platform_compatible_process()`
keeps the `anyio.Process`/`FallbackProcess` object entirely local to its own
closure. A "get the PID, then call resource.prlimit(pid, ...)" approach is
therefore a non-starter on any platform: there is no PID reachable to call
it on. Two different real mechanisms are used instead:

  - POSIX (Linux, macOS): `wrap_command_posix()` prepends `sh -c '... exec
    "$0" "$@"'` to the launch command, calling the `ulimit` shell builtin
    (RLIMIT_AS for memory, RLIMIT_CPU for CPU seconds) BEFORE exec-ing the
    real command. Limits are inherited by whatever process the SDK spawns
    next, without ever needing that process's PID. The real command/args
    are passed as shell positional parameters ($0, $@), not string-
    concatenated into the shell command text, so argument content (spaces,
    quotes) can't break out into the shell command itself.

    Verified for real before writing this: `ulimit -t` (CPU time) fails
    outright on Windows even under a POSIX-compatible shell (MSYS2's sh) —
    "cannot modify limit: Invalid argument" — because Windows has no
    RLIMIT_CPU concept at the OS level at all. This is why Windows gets a
    structurally different mechanism below, not a weaker version of this
    same one.

  - Windows: no ulimit-equivalent shell builtin exists. `find_new_child_pid()`
    locates the actually-spawned process by PID after the MCP connection is
    established (psutil: a new child of this process, matching command
    name, that appeared after the call started), then
    `apply_windows_job_limits()` assigns it to a Job Object configured with
    a memory limit (`ProcessMemoryLimit`) and CPU time limit
    (`PerProcessUserTimeLimit`) via pywin32. Best-effort: if the process has
    already exited by the time we look for it (a very fast call), or pywin32
    isn't installed, this degrades to no limit being applied rather than
    crashing the call — the underlying MCP call still completes or fails on
    its own merits.

Found via real CI on real macOS hardware, not assumed (a local dev machine
can't verify this): `max_memory_mb`'s `ulimit -v` (RLIMIT_AS) is applied on
macOS but not reliably enforced — a process allocating 500MB under a
nominal 32MB ceiling exits successfully instead of being killed. This is a
well-documented characteristic of macOS's XNU kernel (its VM subsystem
doesn't tie process termination to address-space limits the way Linux and
Windows do), not a bug in `wrap_command_posix()` — `max_cpu_seconds`'s
`ulimit -t` (RLIMIT_CPU) works correctly on macOS, confirmed by CI.

Real fix rather than an accepted gap: since `ulimit -v` doesn't tie
termination to the address-space limit on macOS, `watch_memory_macos()`
polls the actual spawned process's real RSS (resident set size) via
`psutil` and kills it directly the moment it crosses `max_memory_mb` — the
same "find the real PID via psutil, since the `mcp` SDK never exposes it"
technique `find_new_child_pid()` already uses for Windows (that function
was never actually Windows-specific in its own implementation — only its
one caller was — so it's shared by both paths now). `runtime.py`'s
`McpStdioAdapter` runs this as a background task alongside the batch of
tool calls when `sys.platform == "darwin"` and `max_memory_mb` is declared,
cancelling it once the batch finishes either way. So in practice:
`max_cpu_seconds` is reliably enforced on Linux, macOS, and Windows via
`ulimit -t`/Job Objects; `max_memory_mb` is enforced on Linux and Windows
the same way, and on macOS via this polling watchdog instead — real
enforcement on all three platforms, by two different mechanisms depending
on what each OS actually gives you to work with.
"""

from __future__ import annotations

import asyncio
import sys
import time


class SandboxError(Exception):
    """Raised when a declared resource limit genuinely cannot be applied at
    all (e.g. pywin32 isn't installed on Windows) — not raised for benign
    races like the process having already exited."""


def wrap_command_posix(command: str, args: list[str], max_memory_mb: int | None, max_cpu_seconds: int | None) -> tuple[str, list[str]]:
    """Return a new (command, args) that, when exec'd on Linux/macOS,
    applies the given ulimits before running the original command. Only
    call this on POSIX platforms — Windows has no `sh`/`ulimit`."""
    limit_parts = []
    if max_memory_mb is not None:
        limit_parts.append(f"ulimit -v {max_memory_mb * 1024}")  # ulimit -v is in KB
    if max_cpu_seconds is not None:
        limit_parts.append(f"ulimit -t {max_cpu_seconds}")
    if not limit_parts:
        return command, args

    limits_script = "; ".join(limit_parts)
    # $0/$@ are the real command/args, passed as actual argv entries below —
    # never interpolated into limits_script's string, so argument content
    # can't inject extra shell commands.
    wrapped_script = f'{limits_script}; exec "$0" "$@"'
    return "sh", ["-c", wrapped_script, command, *args]


def find_new_child_pid(command: str, since: float, timeout_s: float = 5.0) -> int | None:
    """Poll for a new direct child of this process whose executable matches
    `command`, that appeared after `since` (a time.monotonic() timestamp
    taken just before the launch). Returns None if nothing matched within
    timeout_s — a benign race (e.g. a very fast call that already
    finished), not an error.

    Pure `psutil` logic, not actually platform-specific despite originally
    only being called from the Windows Job Object path — `watch_memory_macos`
    below reuses it unchanged to find the real PID it needs to poll."""
    import psutil  # lazy: only needed on the resource-limit paths that need a real PID

    this_process = psutil.Process()
    deadline = time.monotonic() + timeout_s
    command_name = command.rsplit("\\", 1)[-1].rsplit("/", 1)[-1].lower()

    while time.monotonic() < deadline:
        for child in this_process.children(recursive=True):
            try:
                if child.create_time() < since:
                    continue
                exe_name = (child.name() or "").lower()
                if command_name in exe_name or exe_name in command_name:
                    return child.pid
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        time.sleep(0.05)
    return None


def apply_windows_job_limits(pid: int, max_memory_mb: int | None, max_cpu_seconds: int | None) -> None:
    """Windows only: assign the process at `pid` to a new Job Object
    configured with the given memory/CPU-time limits. Raises SandboxError
    if pywin32 isn't installed (a real prerequisite failure worth
    surfacing) but tolerates the process having already exited (a benign
    race, not something the caller should crash over)."""
    if sys.platform != "win32":
        raise SandboxError("apply_windows_job_limits() is Windows-only")

    try:
        import win32api
        import win32con
        import win32job
    except ImportError as e:
        raise SandboxError(
            "wraps.resource_limits is declared but pywin32 isn't installed — "
            "install the 'sandbox' extra (pip install thinkingfabric[sandbox]) to enforce resource limits on Windows"
        ) from e

    try:
        process_handle = win32api.OpenProcess(win32con.PROCESS_ALL_ACCESS, False, pid)
    except win32api.error:
        return  # process already exited — benign race, nothing to limit

    job_handle = win32job.CreateJobObject(None, "")
    limit_info = win32job.QueryInformationJobObject(job_handle, win32job.JobObjectExtendedLimitInformation)

    flags = limit_info["BasicLimitInformation"]["LimitFlags"]
    if max_memory_mb is not None:
        limit_info["ProcessMemoryLimit"] = max_memory_mb * 1024 * 1024
        flags |= win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
    if max_cpu_seconds is not None:
        # 100-nanosecond units, matching Windows' native PerProcessUserTimeLimit representation
        limit_info["BasicLimitInformation"]["PerProcessUserTimeLimit"] = max_cpu_seconds * 10_000_000
        flags |= win32job.JOB_OBJECT_LIMIT_PROCESS_TIME
    limit_info["BasicLimitInformation"]["LimitFlags"] = flags

    win32job.SetInformationJobObject(job_handle, win32job.JobObjectExtendedLimitInformation, limit_info)
    win32job.AssignProcessToJobObject(job_handle, process_handle)


async def watch_memory_macos(pid: int, max_memory_mb: int, poll_interval_s: float = 0.05) -> bool:
    """macOS-only real fallback for the RLIMIT_AS gap documented in this
    module's docstring: polls the process at `pid`'s actual RSS (resident
    set size — real memory currently in use, not just address-space
    reservation) via `psutil`, and kills it directly the moment it crosses
    `max_memory_mb`. Returns True if it had to kill the process for
    exceeding budget, False if the process exited (or was never found) on
    its own first — the caller uses this to tell "killed for exceeding
    budget" apart from "finished normally".

    A tight but not zero poll interval (default 50ms): frequent enough to
    catch a fast allocation spike before it does much damage, without
    spinning the CPU pointlessly for a check this cheap.

    A real bug found via CI, not assumed: a process that exits quickly
    becomes a zombie until something reaps it (its parent calling
    `wait()`/`waitpid()`) — and on Linux, `psutil.Process.is_running()`
    still reports True for a zombie, since it only checks that the PID
    entry still exists in the process table, not whether the process has
    actually finished. If nothing else reaps the child while this loop is
    still running (a real ordering issue when the caller reaps it only
    *after* this function returns), the loop would wait forever for
    `is_running()` to become False, which it never would. Checking for
    `psutil.STATUS_ZOMBIE` explicitly closes that gap — a zombie means the
    process is done in every sense that matters here, independent of
    whether anyone has reaped it yet."""
    import psutil

    limit_bytes = max_memory_mb * 1024 * 1024
    try:
        process = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return False

    while True:
        try:
            if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                return False
            if process.memory_info().rss > limit_bytes:
                process.kill()
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False
        await asyncio.sleep(poll_interval_s)

"""Real tests for sandbox.py's resource-limit enforcement. Fast, string-level
unit tests run in the default suite; tests that actually spawn a subprocess
and verify the OS genuinely kills/limits it are marked `security` (heavier,
run explicitly — same tier as the rest of this project's real hardening
tests)."""

import asyncio
import subprocess
import sys
import time

import pytest

from thinkingfabric import sandbox

pytestmark_posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX-only: ulimit/sh")
pytestmark_windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only: Job Objects")
# Found via real CI, not assumed: macOS's XNU kernel does not reliably
# enforce RLIMIT_AS (ulimit -v) — a process allocating 500MB under a
# nominal 32MB limit exits successfully (code 0) instead of being killed.
# This is a well-documented macOS characteristic (its VM subsystem doesn't
# tie process termination to address-space limits the way Linux/Windows
# do), not a bug in wrap_command_posix() — RLIMIT_CPU (ulimit -t) DOES
# work correctly on macOS, confirmed by the CPU test below passing there.
pytestmark_memory_enforcement = pytest.mark.skipif(
    sys.platform in ("win32", "darwin"),
    reason="memory-limit enforcement: POSIX ulimit -v is Linux-only in practice (macOS's XNU kernel doesn't reliably enforce RLIMIT_AS); Windows uses a different mechanism tested separately",
)


def test_wrap_command_posix_with_no_limits_returns_unchanged():
    command, args = sandbox.wrap_command_posix("python", ["-m", "foo"], None, None)
    assert command == "python"
    assert args == ["-m", "foo"]


def test_wrap_command_posix_with_memory_limit_wraps_in_sh():
    command, args = sandbox.wrap_command_posix("python", ["-m", "foo"], max_memory_mb=256, max_cpu_seconds=None)
    assert command == "sh"
    assert args[0] == "-c"
    assert "ulimit -v 262144" in args[1]  # 256 MB in KB
    assert args[2:] == ["python", "-m", "foo"]


def test_wrap_command_posix_with_cpu_limit():
    command, args = sandbox.wrap_command_posix("python", [], max_memory_mb=None, max_cpu_seconds=5)
    assert "ulimit -t 5" in args[1]


def test_wrap_command_posix_arguments_are_not_shell_interpolated():
    """The real/args pass through as $0/$@ positional parameters, not
    string-concatenated into the shell command — an argument containing
    shell metacharacters must not be able to inject a second command."""
    command, args = sandbox.wrap_command_posix("python", ["--arg", "; rm -rf /"], max_memory_mb=64, max_cpu_seconds=None)
    # the dangerous argument must appear only as a literal argv entry passed
    # to sh, never inside the limits_script string sh actually interprets
    assert "; rm -rf /" not in args[1]
    assert args[-1] == "; rm -rf /"


def test_find_new_child_pid_returns_none_when_nothing_matches():
    assert sandbox.find_new_child_pid("no-such-command-anywhere", since=time.monotonic(), timeout_s=0.2) is None


def test_apply_windows_job_limits_raises_off_windows():
    """Calling the Windows-only function on a non-Windows platform must
    fail clearly and immediately, not silently no-op."""
    if sys.platform == "win32":
        pytest.skip("this specific check only applies off-Windows")
    with pytest.raises(sandbox.SandboxError, match="Windows-only"):
        sandbox.apply_windows_job_limits(pid=1, max_memory_mb=64, max_cpu_seconds=None)


@pytestmark_memory_enforcement
@pytest.mark.security
def test_posix_memory_limit_actually_kills_a_memory_hungry_process():
    """Real enforcement, not just that the command runs: a process trying
    to allocate far more than its ulimit -v ceiling must be killed by the
    OS (non-zero exit), not merely slowed down. Linux only in practice —
    see pytestmark_memory_enforcement's comment for why macOS is excluded."""
    command, args = sandbox.wrap_command_posix(
        sys.executable,
        ["-c", "x = bytearray(500 * 1024 * 1024)"],  # try to allocate 500MB
        max_memory_mb=32,
        max_cpu_seconds=None,
    )
    result = subprocess.run([command, *args], capture_output=True, timeout=15)
    assert result.returncode != 0


@pytestmark_posix
@pytest.mark.security
def test_posix_memory_limit_does_not_break_normal_small_allocations():
    """The other half of proving this is real, not just destructive: a
    generous limit must NOT interfere with a process that behaves
    normally."""
    command, args = sandbox.wrap_command_posix(
        sys.executable,
        ["-c", "x = bytearray(1024 * 1024); print('ok')"],  # 1MB, trivial
        max_memory_mb=256,
        max_cpu_seconds=None,
    )
    result = subprocess.run([command, *args], capture_output=True, timeout=15)
    assert result.returncode == 0
    assert b"ok" in result.stdout


@pytestmark_posix
@pytest.mark.security
def test_posix_cpu_limit_actually_kills_a_cpu_spinning_process():
    """Real enforcement: a tight CPU-time ulimit must terminate a process
    stuck in a busy loop within roughly that budget, not let it run forever."""
    command, args = sandbox.wrap_command_posix(
        sys.executable,
        ["-c", "\nwhile True:\n    pass\n"],
        max_memory_mb=None,
        max_cpu_seconds=1,
    )
    started = time.monotonic()
    result = subprocess.run([command, *args], capture_output=True, timeout=15)
    elapsed = time.monotonic() - started
    assert result.returncode != 0
    assert elapsed < 10  # generous upper bound; real kill happens within ~1-2s of the 1s budget


# A real hang was found via CI, not assumed, on both watch_memory_macos
# tests below — neither had a bound on how long it could wait, unlike
# every other "kill a hungry process" test here (which all use
# subprocess.run(..., timeout=15)). Wrapping the watchdog call in
# asyncio.wait_for(..., timeout=15) means a genuine platform quirk now
# fails cleanly and fast instead of hanging the whole suite forever — which
# is exactly what let the ACTUAL root cause surface immediately: a zombie-
# process detection gap in sandbox.watch_memory_macos() itself, fixed there
# (see its docstring), not a memory-allocation issue in this test's payload.
# Writing a byte into every page here is kept anyway as cheap, real
# insurance that RSS genuinely reflects the allocation regardless of
# platform/allocator, even though it wasn't the actual cause of the hang.
_ALLOCATE_AND_TOUCH_300MB = (
    "import time; time.sleep(0.3); "
    "x = bytearray(300 * 1024 * 1024); "
    "[x.__setitem__(i, 1) for i in range(0, len(x), 4096)]; "
    "time.sleep(5)"
)


@pytest.mark.security
def test_watch_memory_macos_kills_a_process_that_exceeds_budget():
    """Real fix for the macOS RLIMIT_AS gap above: watch_memory_macos()
    itself is pure psutil polling logic with no platform-specific syscalls,
    so it's genuinely testable on every OS this project's CI runs on, even
    though it's only ever *called* from runtime.py on darwin (Linux/Windows
    already get real enforcement via ulimit/Job Objects). Spawns a process
    that sleeps briefly (giving the watchdog a moment to start watching)
    then allocates far more than its budget, touching every page — the
    watchdog must kill it."""
    proc = subprocess.Popen([sys.executable, "-c", _ALLOCATE_AND_TOUCH_300MB])
    try:
        was_killed = asyncio.run(
            asyncio.wait_for(sandbox.watch_memory_macos(proc.pid, max_memory_mb=64, poll_interval_s=0.05), timeout=15)
        )
        proc.wait(timeout=15)
        assert was_killed is True
        assert proc.returncode != 0
    finally:
        if proc.poll() is None:
            proc.kill()


@pytest.mark.security
def test_watch_memory_macos_does_not_kill_a_well_behaved_process():
    """The other half of proving this is real enforcement, not just
    destructive: a process that stays under budget must run to completion
    untouched, and watch_memory_macos() must report it wasn't killed."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "x = bytearray(1024 * 1024)"],  # 1MB, trivial
    )
    try:
        was_killed = asyncio.run(
            asyncio.wait_for(sandbox.watch_memory_macos(proc.pid, max_memory_mb=256, poll_interval_s=0.05), timeout=15)
        )
        proc.wait(timeout=15)
        assert was_killed is False
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()


def test_watch_memory_macos_returns_false_for_a_pid_that_never_existed():
    was_killed = asyncio.run(sandbox.watch_memory_macos(pid=999_999_999, max_memory_mb=64))
    assert was_killed is False


@pytestmark_windows
@pytest.mark.security
def test_windows_job_limits_actually_kill_a_memory_hungry_process():
    """Real enforcement on Windows: assign a spawned process to a Job
    Object with a tight memory limit and confirm the OS actually kills it,
    the same proof the POSIX tests above give for ulimit."""
    # Sleeps briefly before allocating — gives apply_windows_job_limits()
    # time to assign the Job Object before the large allocation is attempted,
    # since (unlike the POSIX pre-exec approach) this limit is only applied
    # after the process has already started running.
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.5); x = bytearray(500 * 1024 * 1024)"],
    )
    try:
        sandbox.apply_windows_job_limits(proc.pid, max_memory_mb=32, max_cpu_seconds=None)
        proc.wait(timeout=15)
        assert proc.returncode != 0
    finally:
        if proc.poll() is None:
            proc.kill()

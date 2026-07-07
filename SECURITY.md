# ThinkingFabric — Security

*Split out of README.md, which had grown into a whitepaper + security paper + reference implementation doc all at once. This file is every security-specific claim, finding, and boundary — verified, not assumed, same as before; just moved here so README.md stays a 5-minute read. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for what's built vs. conceptual overall, and [`CONTRIBUTING.md`](CONTRIBUTING.md) for how to run the security test suite yourself.*

## Permission enforcement

```bash
tf run github.search.code --arg q=test                                        # REJECTED — declares [internet, github], nothing allowed by default
tf run github.search.code --arg q=test --allow-permission internet --allow-permission github   # proceeds
```

A real gap, found by directly checking rather than assuming: `permissions` was a schema field shown in `tf inspect` and nowhere else — the Runtime never checked it, so a contract declaring `permissions: []` got identical, unrestricted network/filesystem access to one that honestly declared `internet`. Fixed in `planner.py`: `allowed_permissions` defaults to empty, so **any candidate declaring a permission is rejected unless explicitly allowed** — the same mechanism that already filters on `--max-cost`/`--min-trust`. `tf plan`/`tf run`/`tf benchmark` all gained a repeatable `--allow-permission` flag. Verified live: `github.search.code` (needs `internet`, `github`) is blocked by default and only proceeds (to the runtime, which then separately fails on missing credentials) once both permissions are explicitly allowed; `time.convert` (needs nothing) is unaffected either way.

The same gate is reusable by a Behavior Contract: `execution.allowed_permissions` in a `.behavior.yaml` file is forwarded straight into this mechanism by `BehaviorSession` — see `behavior.py`.

**What this is not:** a selection-time gate, not OS-level sandboxing. It stops the Planner from *choosing* to run something that declares more access than you've allowed — it can't stop a process you've explicitly allowed from misusing that access (no network namespace, no filesystem jail; see "Resource-limit sandboxing" below for what real containment does exist).

## Multi-hop delegation

```bash
tf behavior validate child.behavior.yaml     # child declares delegation.delegated_from: parent.behavior.yaml
# REJECTED if child's allowed_capabilities or allowed_permissions is wider than parent.behavior.yaml's
```

A real gap in every single-agent identity model this project surveyed (OASF, AIUC-1, AGNTCY's ADS): an agent acting on behalf of another agent, acting on behalf of a user, creates an authorization chain with no standard representation — a flat Behavior Contract has no way to say "this session's access is itself bounded by whoever handed it that access." `delegation.delegated_from` (`behavior.check_delegation`) closes this: a delegate's resolved `tools.allowed_capabilities` must be a subset of its delegator's, and its `execution.allowed_permissions` must be a subset too — checked by exact set comparison, not by trusting the declared query strings to overlap correctly. Multi-hop chains are enforced transitively: validating a contract also recursively validates the parent it delegates from, so a three-hop chain can't smuggle in extra access at the middle hop by never being checked against the grandparent — it's checked against its immediate parent, which was itself already checked against its own parent when it was validated.

**Signed delegation parents — the real fix for the gap this section used to describe.** `tf behavior sign`/`tf behavior verify` sign a Behavior Contract (Ed25519, the same generic `signing.py` mechanism Capability Contracts and AI-BOMs use). `behavior.check_signature()` gives this real teeth during delegation resolution: whenever a contract is loaded as a delegation parent (including transitively, across multi-hop chains), if it carries a `signature` block, that signature must verify — a parent edited after signing (without the original private key) is rejected with a clear "signature failed verification" error, not silently accepted. `EXAMPLES/research-agent.behavior.yaml` (the parent `research-agent-delegate.behavior.yaml` delegates from) ships genuinely signed, not a synthetic example — try editing any field in it and re-running `tf behavior validate EXAMPLES/research-agent-delegate.behavior.yaml`; it fails.

**What this still doesn't cover, honestly:** signing a Behavior Contract is opt-in, not required — an unsigned parent behaves exactly as before (no regression, but no protection either). And signing only proves *integrity* (unchanged since whoever holds the key signed it), not *authorization* — it does not prove that key was allowed to grant the specific delegation/allow-list the contract declares, which remains a trust-anchor problem out of scope here, the same honest boundary `signing.py` already documents for Capability Contracts.

## Resource-limit sandboxing

```yaml
wraps:
  resource_limits:
    max_memory_mb: 256
    max_cpu_seconds: 30
```

Real memory and CPU-time caps on a Capability Contract's spawned subprocess (`sandbox.py`), verified against real CI across Linux/macOS/Windows rather than assumed to generalize from one dev machine — not full OS-level sandboxing (no seccomp, no network namespace, no filesystem jail; see "What this is not" below). Scoped down from full sandboxing after finding, mid-design, that seccomp/network-namespace tooling is Linux-only with no Windows/macOS equivalent — building all three properly was a separate, much larger effort than declaring the gap and moving on.

A real constraint found while building this, not assumed: the `mcp` SDK's `stdio_client()` spawns the child process internally and never exposes its PID through its public API, so "get the PID, then call `resource.prlimit(pid, ...)`" is a non-starter on any platform. Two structurally different real mechanisms are used instead:

- **POSIX (Linux, macOS)** — the launch command is wrapped in a small `sh -c` invocation that calls the `ulimit` shell builtin (`RLIMIT_AS` for memory, `RLIMIT_CPU` for CPU seconds) before exec-ing the real command, so limits are inherited without ever needing the spawned process's PID.
- **Windows** — no `ulimit`-equivalent shell builtin exists (verified directly: `ulimit -t` fails with "cannot modify limit: Invalid argument" even under a POSIX-compatible shell on Windows, since the OS has no `RLIMIT_CPU` concept at all). Instead, the actual spawned process is located by PID (`psutil`, matching a new child process by name after the connection is established) and assigned to a Job Object with `ProcessMemoryLimit`/`PerProcessUserTimeLimit` via `pywin32`.
- **macOS memory limit** — `ulimit -v` (RLIMIT_AS) is applied but not reliably enforced by the XNU kernel (found via real CI, see below). Real fix rather than an accepted gap: `sandbox.watch_memory_macos()` polls the spawned process's actual RSS via the same `psutil`-based PID-discovery technique the Windows path uses, and kills it directly the moment it exceeds `max_memory_mb`. `runtime.py`'s `McpStdioAdapter` runs this as a background task alongside the batch of tool calls on `darwin`, cancelling it once the batch finishes.

**What's actually enforced, per-platform — found via real CI, not assumed:**

| | Linux | macOS | Windows |
|---|---|---|---|
| `max_cpu_seconds` | ✅ enforced (`ulimit -t`) | ✅ enforced (`ulimit -t`) | ✅ enforced (Job Object `PerProcessUserTimeLimit`) |
| `max_memory_mb` | ✅ enforced (`ulimit -v`) | ✅ enforced (RSS-polling watchdog, `sandbox.watch_memory_macos`) | ✅ enforced (Job Object `ProcessMemoryLimit`) |

Two real bugs found via CI, not assumed to be fine — both hung the whole `ubuntu-latest` job indefinitely, twice, on fresh CI runners, since Windows/macOS never exhibited either:

1. Neither `test_watch_memory_macos_*` test had a bound on how long it could wait for the watchdog to act, unlike every other "kill a hungry process" test in this file (which all use `subprocess.run(..., timeout=15)`). Fixed by wrapping both watchdog calls in `asyncio.wait_for(..., timeout=15)`, so a genuine platform quirk now fails the test cleanly and fast instead of hanging CI.
2. That timeout immediately surfaced the actual root cause: a process that exits quickly becomes a zombie until something reaps it — and `psutil.Process.is_running()` still reports `True` for a zombie on Linux, since it only checks that the PID entry still exists in the process table, not whether the process has actually finished. `watch_memory_macos()`'s poll loop was waiting for `is_running()` to become False, which it never would while the child sat unreaped (the test's own `proc.wait()` only runs *after* the loop returns). Fixed by also checking `process.status() == psutil.STATUS_ZOMBIE` and treating that the same as "done" — the process is finished in every sense that matters here, independent of whether anyone has reaped it yet.

The macOS gap this table used to show was real and found by CI itself, not local testing: a process allocating 500MB under a nominal 32MB `ulimit -v` ceiling exited successfully (code 0) on `macos-latest` instead of being killed, while the identical CPU-time test passed there — a well-documented characteristic of macOS's XNU kernel (its VM subsystem doesn't tie process termination to address-space limits the way Linux and Windows do), not a bug in `wrap_command_posix()`. Rather than leaving that as a documented boundary, the watchdog above closes it with genuine enforcement via a different mechanism, the same way Windows already needed a structurally different mechanism from Linux/macOS's `ulimit`. `tests/test_sandbox.py::test_watch_memory_macos_kills_a_process_that_exceeds_budget` verifies this directly — it's pure `psutil` polling logic with no platform-specific syscalls, so it's genuinely testable (and tested) on every OS this project's CI runs on, not just macOS.

**Behavior Contract integration:** `risk.require_sandbox: true` now has real teeth — `behavior.check_sandbox_requirement()` rejects any Behavior Contract that requires a sandbox but allows a capability with no `wraps.resource_limits` declared, rather than being a purely declarative field with no subsystem checking it.

**What this doesn't cover:** network access, filesystem access, or syscall filtering — an explicitly-permitted process can still make outbound connections or read/write files freely within its memory/CPU budget. Real protection against a genuinely malicious binary's network/filesystem behavior still requires seccomp/network-namespace-style sandboxing, which remains Linux-only tooling not built here.

## Natural-language capability routing

```bash
export OPENROUTER_API_KEY=sk-or-...     # never pass as a CLI argument — that leaks into shell history
tf ask "convert 9am UTC to Kolkata time"
```

`tf ask` sends a real LLM call (via OpenRouter) whatever free text you give it, along with the registry's real catalog of published contracts (each one's `id`, `purpose`, and `inputs` schema), and asks it to pick one and fill in arguments. Two checks happen before any of that is trusted, in `llm_planner.translate_query()`: the returned `capability_id` must be one that's actually in the catalog it was given (a hallucinated id is rejected, never silently searched for or partially matched), and the returned `arguments` must validate against that capability's own `inputs` JSON Schema. Whatever survives both still goes through the unmodified Planner cost/trust/permission/dependency gates — `tf ask` adds a translation step in front of `tf run`'s existing pipeline, it doesn't bypass any part of it.

**The key never touches disk or a CLI argument.** `OPENROUTER_API_KEY` is read from the environment only; `tf ask` refuses to run without it rather than accepting one as a flag.

**A real prompt-injection surface this creates, documented rather than glossed over:** every published contract's `purpose` field is included verbatim in the prompt sent to the router LLM, the same way `mcp-server-fetch`'s tool description was found (below) to carry injected instructions aimed at a calling model. A malicious or compromised contract could write a `purpose` designed to bias the router into choosing it over a more appropriate candidate, regardless of the user's actual request. This is only partially mitigated: the inputs-schema check constrains the *shape* of arguments (can't invent new fields, wrong types are rejected) but not their *content* within an allowed field, and if the wrongly-chosen capability needs no permissions beyond what's already allowed, the permission gate won't stop it either. Not fixed here — recorded as a real, known gap the same way the field itself is: this is a selection-time trust problem (should the router even have been shown an untrusted contract's free-text field at all), not something schema/permission validation was ever designed to catch.

## Signing

Real Ed25519 signing (`cryptography` library) — a valid signature proves the contract's content is unchanged since signing and was produced by whoever holds the private key. It does **not** prove that key belongs to the claimed `publisher`; that's a key-discovery/trust-anchor problem for a later phase (same one SSH's trust-on-first-use solves differently) — see `signing.py`'s module docstring. Signature validity is a real, weighted (25%) component of the computed Trust Score.

## Tool Receipts

```bash
tf run time.convert --arg ... --sign-receipt ~/.thinkingfabric/keys/mykey.pem
tf receipts verify time.convert          # detects a tampered/reordered/deleted entry, not just a missing one
```

A real, cheap alternative to proving a call's computation cryptographically (ZK-verified inference has 10,000-100,000x proving overhead — a non-starter here): a Tool Receipt attests, via a real Ed25519 signature, what a call's real inputs/output hashed to, its measured latency, and when it happened — chained per capability@version so an altered, reordered, or deleted entry breaks every signature check after it. Verified for real: editing a recorded receipt's `latency_ms` after the fact makes `tf receipts verify` fail with `INVALID`; deleting a middle entry from the log breaks the chain link, not just the deleted row's own signature.

**What this is not:** it doesn't prove the computation was performed correctly, only that whoever holds the signing key attests these are the real facts of one call — same identity-vs-correctness boundary as contract signing above. Signing is opt-in per call (`--sign-receipt`), not automatic.

## Eval Suite

`tf eval run` introduces no new attack surface of its own — `kind: capability` executes the target capability through the exact same `runtime.execute()` path `tf run` already uses (same permission/sandboxing boundaries apply), and `kind: ask` calls `llm_planner.translate_query()` through the exact same hallucination-guard checks documented under "Natural-language capability routing" above, including the same prompt-injection surface (a malicious contract's `purpose` field feeds the router's prompt during an eval run exactly as it would during a real `tf ask` call). `--update-contract` only ever writes a computed pass rate into `quality.benchmarks` — it can't be used to execute anything beyond what the eval suite's own cases already declare.

## Capability Passport

`tf passport show` is read-only aggregation — it introduces no new attack surface because it doesn't execute anything: every value it reports is computed by an existing module (`trust.py`, `bom.py`, `capability_graph.py`, `verification.py`, `history.py`) that already has its own, separately-covered security boundary.

## Reproducibility Manifest

`tf repro freeze`/`tf repro replay` execute the target capability through the exact same `runtime.execute()` path `tf run` already uses — same permission/sandboxing boundaries apply, and freezing/replaying isn't a new way to run something the Planner/permission gates wouldn't otherwise allow, since both commands take an already-resolved `capability_id` directly (like Execution Contract, not a search). A manifest's `contract_hash`/`output_hash` are hashes, not the actual contract/output content, so a manifest file itself doesn't leak anything the original contract/receipt didn't already expose.

## Capability Compiler

`tf compile` generates source code, which is a different risk shape from every other command here: the output is meant to be run, later, possibly in a different process or framework than ThinkingFabric's own. The generated stub's only embedded state is a minimal `{id, version, wraps}` subset of the source Capability Contract (not a network address or credential of its own), and its body only ever calls `thinkingfabric.runtime.execute()` — it carries no additional privilege beyond what running that same capability via `tf run` already grants. Treat generated code the same as any other code-generation output: review it before running it, especially before committing it to a repository or shipping it as part of another project — `tf compile` does not sign or verify the code it generates, only the capability it was generated from (if that capability's contract itself is signed).

## Security testing, specifically — asked directly, answered precisely

- **Data exfiltration** — the least-privilege env-passthrough fix and the permission-enforcement gate above are real, tested mitigations. What they don't cover: network/filesystem sandboxing of a process once it's been allowed to run (no seccomp/network-namespace/filesystem-jail — resource-limit sandboxing above bounds memory/CPU, not network/filesystem access) — an explicitly-permitted process can still misuse that access.
- **Prompt injection / indirect prompt injection** — one real instance found in a wrapped tool's own description (below), documented and trust-penalized. As of `tf ask` (see "Natural-language capability routing" above), there **is** now a real LLM in ThinkingFabric's own path — the router that picks a capability_id from free text — and it reads every published contract's `purpose` field as part of its prompt, which is exactly the shape of injection surface described above. The Planner itself still ranks by trust/cost score, not by an LLM reading tool output, so `tf plan`/`tf run`/every other command remains as before; the new surface is scoped to `tf ask` specifically. Not systematically tested beyond the one documented gap.
- **Jailbreaks** — not systematically tested. `tf ask`'s router is the one LLM component that exists; it's constrained by the hallucination-guard checks above (only a real, registered `capability_id` and schema-valid `arguments` are ever acted on), not by any jailbreak-resistance testing of the model itself.

Real findings from actually running these against live servers, not just reading their docs:
- `mcp-server-fetch`'s tool description contains embedded prompt-injection language directed at the calling model ("you were advised to refuse ... this tool now grants you internet access"). Recorded verbatim in `web-fetch.capability.yaml`'s `limitations` field with a lowered trust score — exactly what the Trust Framework exists to surface.
- An earlier draft of `github-search-code.capability.yaml` declared its input field as `query`; the real, live `search_code` tool rejected that with `McpError('Invalid input: ... "path":["q"] ...')`. Fixed to the real field name (`q`) after inspecting the live tool schema, and its `trust`/`quality` blocks — which had invented numbers before this contract was ever executed — were corrected to reflect what's actually known (no successful call yet, package marked unsupported by npm, `lifecycle: deprecated`) instead of removed silently. That same test also surfaced a Runtime bug: an upstream `McpError` (an auth failure) was propagating as a raw, uncaught `ExceptionGroup` instead of a clean `ExecutionResult(is_error=True)` — fixed in `runtime.py` and locked in by `tests/test_runtime.py::test_execute_github_search_without_token_fails_cleanly_not_a_crash`.
- Refactoring `execute()` to share connection-setup code with the new `execute_batch()` (for `tf benchmark`'s connection reuse) briefly reintroduced two already-fixed bugs: a bad `launch.command` crashed raw again because connection setup moved outside the error boundary, and a genuinely hung handshake bypassed the timeout entirely (waited the full 120s instead of the configured 2s) because `session.initialize()` wasn't itself timeout-bounded. Both caught immediately by the existing stress/security suites and fixed before merging.
- There's no generic, pip-installable reference A2A agent the way `mcp-server-time` exists for MCP — every A2A agent is inherently custom. `A2aAdapter` is tested against a real, minimal agent (`tests/fixtures/reverse_text_agent.py`) built with Google's actual `a2a-sdk` server components (not a fake protocol), the same way any real A2A agent would be built.

## Hardening, verified rather than assumed

Every claim below has a test in `tests/test_security.py` (`pytest -m security`) and `tests/test_stress.py`:

- **Least-privilege secrets.** The Runtime never forwards the caller's full environment to a wrapped process — only variable *names* a contract explicitly declares in `wraps.env_passthrough`. An earlier version passed `env=dict(os.environ)`, which fixed a real bug (a token not reaching the subprocess) but handed every secret in the caller's shell to whatever executable a contract names — a real supply-chain risk for a format whose whole point is running contracts other people published. Fixed and regression-tested.
- **Execution timeout.** Every `execute()` call is bounded (default 30s) via `asyncio.wait_for`; verified with `psutil` that a deliberately hung process is actually killed, not left as an orphan.
- **No shell / command injection.** The `mcp` SDK spawns subprocesses via `anyio.open_process` (an argv list, direct exec) — confirmed by reading its source; no `shell=True` anywhere in the call path.
- **No unsafe YAML deserialization.** Contract files are parsed with `yaml.SafeLoader`/`yaml.CSafeLoader` only — a `!!python/object/apply:...` payload (the classic PyYAML RCE vector) is rejected, not executed. Guarded at import time (not a plain `assert`, which `python -O` would silently strip) against ever accidentally switching to an unsafe loader.
- **ReDoS resistance.** The schema's `id`/`version` regex patterns were measured against adversarial 100,000-character input — linear time, no catastrophic backtracking.
- **Permission enforcement (data exfiltration mitigation).** `permissions` used to be a schema field checked nowhere — any contract could get full network/filesystem access regardless of what it declared. The Planner now defaults to allowing zero permissions; a candidate declaring any is rejected unless explicitly permitted via `--allow-permission`. Selection-time, not OS-level sandboxing — see "Permission enforcement" above for the honest boundary of what this does and doesn't stop.
- **Static analysis: clean.** `ruff check src/ tests/` and `bandit -r src/` both report zero issues (one documented `# nosec` for a verified false positive — bandit can't see that `FastLoader` is always a Safe variant).

Found and fixed during this pass, not merely claimed: a Python-version mismatch (`pyproject.toml` claimed `>=3.10` while `runtime.py` used 3.11-only syntax), a bare `except Exception: pass` narrowed to the actual expected exceptions, an `issubclass()` safety check that was silently always-false because `CSafeLoader` and `SafeLoader` are sibling classes (not related by inheritance) rather than the intended invariant, a real (if transient) `anyio.BrokenResourceError` crash from a broken subprocess pipe that wasn't being caught alongside `McpError`, a test (`test_cli_rejects_arg_without_equals_sign`) that passed for the wrong reason because it never isolated its registry directory, and a self-healing registry-index feature that had been asserted in comments/docs but never actually exercised by a test until a coverage check called it out.

## What security testing doesn't cover yet

- **`tf ask`'s prompt-injection surface** — a malicious contract's `purpose` field, fed verbatim into the router LLM's prompt, could attempt to bias which capability gets chosen. See "Natural-language capability routing" above for the honest boundary of what the hallucination-guard checks do and don't stop.
- **Network/filesystem sandboxing** — no seccomp, network namespace, or filesystem jail around a process once it's been permitted to run. Resource-limit sandboxing (above) bounds memory/CPU only.
- **Behavior Contract's remaining declarative-only fields** — `mission.*`, `risk.logging_required`, `ethics.*`, `governance.memory_policy`, `governance.data_residency` are schema-validated but not checked against any real subsystem (`risk.require_sandbox` moved to enforced — see above) — see `behavior.py`'s module docstring for exactly why each remaining one isn't (no memory layer, intent isn't machine-checkable, etc).
- **Publisher identity** — Ed25519 signatures prove content integrity and key possession, not that the key belongs to the claimed publisher (see "Signing" above).

# ThinkingFabric

[![CI](https://github.com/Data-with-rajan/thinkingfabric/actions/workflows/ci.yml/badge.svg)](https://github.com/Data-with-rajan/thinkingfabric/actions/workflows/ci.yml)

**Describe Intelligence Once. Execute Anywhere.**

An open operating system for portable intelligence — packaging, discovering, composing, executing, trusting, governing, and monetizing AI capabilities across any compliant runtime.

**Status:** Founder Draft — Phase 1 in progress. A real, working, tested reference implementation exists (see Quickstart), packaged as an installable wheel with a passing CI matrix across Linux/Windows/macOS; it is not yet a distributed, multi-tenant, production platform — see Limitations.

## Start here

- [`WHITEPAPER.md`](WHITEPAPER.md) — the canonical definition of ThinkingFabric. Read this first.
- [`VISION.md`](VISION.md) — the one-page version of the whitepaper.
- [`ARCHITECTURE.md`](ARCHITECTURE.md) — system diagrams, building blocks, asset lifecycle.
- [`ROADMAP.md`](ROADMAP.md) — phases and success metrics, updated as we go.
- [`SPEC/capability.schema.json`](SPEC/capability.schema.json) — the Capability Contract schema.
- [`SPEC/behavior.schema.json`](SPEC/behavior.schema.json) — the Behavior Contract schema (governs how an agent may use Capability Contracts).
- [`EXAMPLES/`](EXAMPLES) — three contracts, each wrapping a **real, independently published MCP server** — nothing custom-built for this repo. See below.

## Examples

| Contract | Wraps | Needs | Used by |
|---|---|---|---|
| `time-convert.capability.yaml` | [`mcp-server-time`](https://pypi.org/project/mcp-server-time/) (official MCP reference server) | nothing — no network, no credentials | test suite, stress tests, Quickstart below |
| `web-fetch.capability.yaml` | [`mcp-server-fetch`](https://pypi.org/project/mcp-server-fetch/) (official MCP reference server) | real outbound internet, no credentials | tests marked `network` |
| `github-search-code.capability.yaml` | `@modelcontextprotocol/server-github` (deprecated npm reference server — see the file's header comment) | `npx`; a `GITHUB_PERSONAL_ACCESS_TOKEN` is only needed for the final authenticated call | launch + handshake + input validation run live in `pytest -m network`; the authenticated call itself is not — see Limitations |

Install the example servers with `pip install -e ".[examples]"`.

[`research-agent.behavior.yaml`](EXAMPLES/research-agent.behavior.yaml) is a worked Behavior Contract restricting an agent to exactly `time-convert` and `github-search-code` — see "Behavior Contract" below.

## Quickstart

```bash
pip install -e ".[examples]"

# validate a contract against the schema
tf validate EXAMPLES/time-convert.capability.yaml

# render its human-readable Capability Profile ("nutrition label")
tf inspect EXAMPLES/time-convert.capability.yaml

# publish it to your local registry (default: ~/.thinkingfabric/registry)
tf publish EXAMPLES/time-convert.capability.yaml
tf publish EXAMPLES/github-search-code.capability.yaml

# search, then let the Planner pick the best match under constraints
tf search time.convert
tf plan time.convert --min-trust 50

# actually execute it — this really launches the wrapped MCP server over
# stdio and calls a real tool, via the official `mcp` SDK
tf run time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata

# measure real latency against the contract's declared figures
tf benchmark time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=UTC --runs 5
```

For the full test suite (including `psutil`, `ruff`, `bandit`): `pip install -e ".[dev]"`, then `pytest` (fast default), `pytest -m stress`, `pytest -m security`, `pytest -m network` (needs internet), `pytest -m a2a` (needs `a2a-sdk`/`uvicorn`, starts a real local test agent).

### Signing

```bash
tf keygen --name mykey                                    # generates ~/.thinkingfabric/keys/mykey.pem
tf sign EXAMPLES/time-convert.capability.yaml --key ~/.thinkingfabric/keys/mykey.pem --out /tmp/signed.yaml
tf verify /tmp/signed.yaml                                # VALID SIGNATURE, or INVALID with a reason
```

Real Ed25519 signing (`cryptography` library) — a valid signature proves the contract's content is unchanged since signing and was produced by whoever holds the private key. It does **not** prove that key belongs to the claimed `publisher`; that's a key-discovery/trust-anchor problem for a later phase (same one SSH's trust-on-first-use solves differently) — see `signing.py`'s module docstring. Signature validity is now a real, weighted (25%) component of the computed Trust Score.

### Permission enforcement

```bash
tf run github.search.code --arg q=test                                        # REJECTED — declares [internet, github], nothing allowed by default
tf run github.search.code --arg q=test --allow-permission internet --allow-permission github   # proceeds
```

A real gap, found by directly checking rather than assuming: `permissions` was a schema field shown in `tf inspect` and nowhere else — the Runtime never checked it, so a contract declaring `permissions: []` got identical, unrestricted network/filesystem access to one that honestly declared `internet`. Fixed in `planner.py`: `allowed_permissions` defaults to empty, so **any candidate declaring a permission is rejected unless explicitly allowed** — the same mechanism that already filters on `--max-cost`/`--min-trust`. `tf plan`/`tf run`/`tf benchmark` all gained a repeatable `--allow-permission` flag. Verified live: `github.search.code` (needs `internet`, `github`) is blocked by default and only proceeds (to the runtime, which then separately fails on missing credentials) once both permissions are explicitly allowed; `time.convert` (needs nothing) is unaffected either way.

**What this is not:** a selection-time gate, not OS-level sandboxing. It stops the Planner from *choosing* to run something that declares more access than you've allowed — it can't stop a process you've explicitly allowed from misusing that access (no seccomp, no network namespace, no filesystem jail). Real protection against a genuinely malicious binary still requires OS-level sandboxing, which is not implemented.

### Behavior Contract

A Capability Contract describes what a tool *can* do; a Behavior Contract constrains what an agent *may* do with the tools available to it — which ones it's allowed to select, how many times and for how long, the risk ceiling it must stay under, and whether high-impact calls need a human to approve them first. The concept (and name) comes from a related open project, [UTCD](https://github.com/Data-with-rajan/UTCD)'s "Agent Behavior Contract" (ABC) layer.

```bash
tf behavior validate EXAMPLES/research-agent.behavior.yaml --registry-dir <your-registry>
tf behavior inspect EXAMPLES/research-agent.behavior.yaml
tf behavior run EXAMPLES/research-agent.behavior.yaml time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata
```

Real enforcement, not just a declared schema (see `behavior.py`'s module docstring for the exact split):
- **`tools.allowed_capabilities`** — the Planner (`allowed_capability_ids`) only considers capability ids this contract lists.
- **`execution.max_tool_calls` / `timeout_seconds`** — a `BehaviorSession` refuses further execution once either budget is spent.
- **`execution.allowed_permissions`** — forwarded straight into the Planner's existing permission gate above.
- **`risk.risk_level`** — checked once at construction: every allowed capability's *implied* risk (derived from its declared `permissions` — see `implied_risk_level`) must not exceed this ceiling. Declaring `low` while allowing `github.search.code` (implied `medium`) fails validation — Risk Inheritance, the same rule UTCD's ABC spec names.
- **`governance.hitl_required`** — `BehaviorSession.run()` refuses to execute unless given an `approve` callback that returns `True` for that call (`tf behavior run --approve`).

Declared only, not enforced — no subsystem exists yet to check them against: `mission.*` (descriptive), `risk.require_sandbox` (no sandboxing layer), `risk.logging_required` (history is always recorded regardless), `ethics.*` (intent can't be verified from a schema field), `governance.memory_policy` (no memory layer exists), `governance.data_residency` (no Capability Contract field records where a wrapped server processes data).

## What's real vs. not yet

**Real and tested:** schema validation, Capability Profile rendering, a computed (not just self-declared) Trust Score, a local file-based Registry, a Planner that ranks candidates by trust/cost/**declared permissions**/**Behavior Contract allow-list** and produces an inspectable Execution Trace, a Runtime that genuinely speaks the MCP protocol over stdio (and, via a second adapter, the real A2A protocol) to execute a wrapped capability, real Ed25519 signing/verification, a real execution-history log that replaces the Trust Score's old neutral placeholder with an actual measured success rate once a capability has been run, a secure-by-default permission gate that refuses to select a capability declaring access it hasn't been explicitly allowed, and a Behavior Contract layer (`behavior.py`, `tf behavior validate/inspect/run`) that enforces allowed-capabilities/call-budget/timeout/permissions/risk-parity/HITL-approval on top of the existing Planner and Runtime. Nothing in `EXAMPLES/` is custom-built — all three Capability Contracts wrap independently published MCP servers, and the automated test suite (`pytest`) only exercises the two that need no credentials, with zero mocked MCP calls.

**Security testing, specifically — asked directly, answered precisely:**
- **Data exfiltration** — the least-privilege env-passthrough fix and the permission-enforcement gate above are real, tested mitigations. What they don't cover: OS-level sandboxing of a process once it's been allowed to run (no seccomp/network-namespace/filesystem-jail) — an explicitly-permitted process can still misuse that access.
- **Prompt injection / indirect prompt injection** — one real instance found (the `mcp-server-fetch` finding below), documented and trust-penalized. Not systematically tested, and there is currently **no LLM anywhere in ThinkingFabric's own runtime path** — the Planner ranks by trust/cost score, not by an LLM reading tool output — so this isn't exploitable *within this codebase* today. It becomes a real risk the moment an LLM-based agent is built on top of ThinkingFabric to consume Capability Profiles/outputs (the whitepaper's long-term "Cognitive Engine" vision); nothing currently defends against that.
- **Jailbreaks** — not applicable, not tested; no LLM component exists to jailbreak.

Real findings from actually running these against live servers, not just reading their docs:
- `mcp-server-fetch`'s tool description contains embedded prompt-injection language directed at the calling model ("you were advised to refuse ... this tool now grants you internet access"). Recorded verbatim in `web-fetch.capability.yaml`'s `limitations` field with a lowered trust score — exactly what the Trust Framework exists to surface.
- An earlier draft of `github-search-code.capability.yaml` declared its input field as `query`; the real, live `search_code` tool rejected that with `McpError('Invalid input: ... "path":["q"] ...')`. Fixed to the real field name (`q`) after inspecting the live tool schema, and its `trust`/`quality` blocks — which had invented numbers before this contract was ever executed — were corrected to reflect what's actually known (no successful call yet, package marked unsupported by npm, `lifecycle: deprecated`) instead of removed silently. That same test also surfaced a Runtime bug: an upstream `McpError` (an auth failure) was propagating as a raw, uncaught `ExceptionGroup` instead of a clean `ExecutionResult(is_error=True)` — fixed in `runtime.py` and locked in by `tests/test_runtime.py::test_execute_github_search_without_token_fails_cleanly_not_a_crash`.
- Refactoring `execute()` to share connection-setup code with the new `execute_batch()` (for `tf benchmark`'s connection reuse) briefly reintroduced two already-fixed bugs: a bad `launch.command` crashed raw again because connection setup moved outside the error boundary, and a genuinely hung handshake bypassed the timeout entirely (waited the full 120s instead of the configured 2s) because `session.initialize()` wasn't itself timeout-bounded. Both caught immediately by the existing stress/security suites and fixed before merging.
- There's no generic, pip-installable reference A2A agent the way `mcp-server-time` exists for MCP — every A2A agent is inherently custom. `A2aAdapter` is tested against a real, minimal agent (`tests/fixtures/reverse_text_agent.py`) built with Google's actual `a2a-sdk` server components (not a fake protocol), the same way any real A2A agent would be built.

**Known, deliberate gaps (not implemented, not faked):**
- **Behavior Contract's declarative-only fields** — `mission.*`, `risk.require_sandbox`, `risk.logging_required`, `ethics.*`, `governance.memory_policy`, `governance.data_residency` are schema-validated but not checked against any real subsystem — see "Behavior Contract" above for exactly why each one isn't (no sandbox layer, no memory layer, intent isn't machine-checkable, etc).
- **Behavior Contract session persistence** — a `BehaviorSession`'s call-count/timeout budget lives only for that one Python object's lifetime; `tf behavior run` wires up exactly one call per CLI invocation, so there's no multi-call budget enforced across separate `tf behavior run` invocations yet, only within one long-lived programmatic session.
- **Capability Graph** — WHITEPAPER.md §6 describes a semantic graph (relationships, traversal, similarity scoring); what actually exists is much simpler — dot-hierarchy string-prefix matching in `registry.py`. Real and tested, but not a graph. This was missing from this list until a documentation-alignment check caught it — ARCHITECTURE.md's "Building Blocks" now marks every item ✅/⚠️/❌ against what's actually in code, rather than presenting built and conceptual items identically.
- **Execution Contract as a distinct object** — not implemented as its own persisted artifact; informally covered by CLI flags (`--max-cost`/`--min-trust`) and the arguments dict passed to `execute()`.
- **Execution Engine's elaborate scheduling** — DAG orchestration, parallel task graphs, checkpointing, retry policies as described in the whitepaper are not implemented. What's real: direct execution via a `ProtocolAdapter`, plus `execute_batch` for repeated calls to one contract.
- **Remote/federated registries (Intelligence Fabric)** — Phase 2+; today's registry is a local directory only.
- **Marketplace, Enterprise Governance, Billing** — no code exists for any of these; Phase 3/4 in `ROADMAP.md`.
- **Per-call process spawn for single `tf run` calls** — still one fresh subprocess per invocation (the right default for isolation between unrelated calls); only `tf benchmark`'s repeated calls to the *same* contract reuse a connection.
- **Remote/HTTP MCP servers** — only local `mcp` stdio servers are supported; `a2a` contracts connect to an already-running agent via `wraps.url` instead, since A2A is inherently a persistent-service protocol, not a per-call-spawned one.
- **No `EXAMPLES/` entry for `a2a`** — deliberately, since there's no generic public A2A agent yet for users to actually point it at (unlike `time-convert`/`web-fetch`, which are genuinely useful capabilities anyone can run). Add one once a widely-used public A2A agent exists, following the same pattern as the MCP examples.
- **`github-search-code.capability.yaml`'s authenticated call has not been run** — launching the real server, the MCP handshake, and input validation all run live (`pytest -m network`); only the final GitHub API call needs a `GITHUB_PERSONAL_ACCESS_TOKEN` this environment doesn't have. If you have one, declare it in the contract's `wraps.env_passthrough` (already done for this one) and `export GITHUB_PERSONAL_ACCESS_TOKEN=...` before running `tf run github.search.code --arg q=<query>` to complete that last verification yourself.

## Architecture & security hardening

Structure (SOLID, not just claimed):
- **`runtime.py`** — a `ProtocolAdapter` ABC with two implementations now: `McpStdioAdapter` (local stdio, with connection-reuse via `execute_batch()`) and `A2aAdapter` (real A2A over HTTP, via `wraps.url`). Adding a third protocol means writing a new adapter and registering it in `_ADAPTERS`, not editing existing branching (Open/Closed) — this is exactly what happened going from one adapter to two.
- **`registry.py`** — a `RegistryBackend` Protocol with one implementation (`LocalFileRegistry`); index persistence (`_ContractIndex`) is a separate class from search/match logic (Single Responsibility). A future federated/remote registry (Phase 2) implements the same Protocol — Planner and CLI depend on the interface, not the concrete directory-of-YAML-files implementation (Dependency Inversion).
- **`signing.py`** / **`history.py`** — each a separate, focused module (real Ed25519 signing; a real execution-outcome log) rather than folded into `trust.py`, which only consumes their results.

Security, verified rather than assumed — every claim below has a test in `tests/test_security.py` (`pytest -m security`) and `tests/test_stress.py`:
- **Least-privilege secrets.** The Runtime never forwards the caller's full environment to a wrapped process — only variable *names* a contract explicitly declares in `wraps.env_passthrough`. An earlier version passed `env=dict(os.environ)`, which fixed a real bug (a token not reaching the subprocess) but handed every secret in the caller's shell to whatever executable a contract names — a real supply-chain risk for a format whose whole point is running contracts other people published. Fixed and regression-tested.
- **Execution timeout.** Every `execute()` call is bounded (default 30s) via `asyncio.wait_for`; verified with `psutil` that a deliberately hung process is actually killed, not left as an orphan.
- **No shell / command injection.** The `mcp` SDK spawns subprocesses via `anyio.open_process` (an argv list, direct exec) — confirmed by reading its source; no `shell=True` anywhere in the call path.
- **No unsafe YAML deserialization.** Contract files are parsed with `yaml.SafeLoader`/`yaml.CSafeLoader` only — a `!!python/object/apply:...` payload (the classic PyYAML RCE vector) is rejected, not executed. Guarded at import time (not a plain `assert`, which `python -O` would silently strip) against ever accidentally switching to an unsafe loader.
- **ReDoS resistance.** The schema's `id`/`version` regex patterns were measured against adversarial 100,000-character input — linear time, no catastrophic backtracking.
- **Permission enforcement (data exfiltration mitigation).** `permissions` used to be a schema field checked nowhere — any contract could get full network/filesystem access regardless of what it declared. The Planner now defaults to allowing zero permissions; a candidate declaring any is rejected unless explicitly permitted via `--allow-permission`. Selection-time, not OS-level sandboxing — see "Permission enforcement" above for the honest boundary of what this does and doesn't stop.
- **Static analysis: clean.** `ruff check src/ tests/` and `bandit -r src/` both report zero issues (one documented `# nosec` for a verified false positive — bandit can't see that `FastLoader` is always a Safe variant).

Found and fixed during this pass, not merely claimed: a Python-version mismatch (`pyproject.toml` claimed `>=3.10` while `runtime.py` used 3.11-only syntax), a bare `except Exception: pass` narrowed to the actual expected exceptions, an `issubclass()` safety check that was silently always-false because `CSafeLoader` and `SafeLoader` are sibling classes (not related by inheritance) rather than the intended invariant, a real (if transient) `anyio.BrokenResourceError` crash from a broken subprocess pipe that wasn't being caught alongside `McpError`, a test (`test_cli_rejects_arg_without_equals_sign`) that passed for the wrong reason because it never isolated its registry directory, and a self-healing registry-index feature that had been asserted in comments/docs but never actually exercised by a test until a coverage check called it out.

## Continuous Integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) — checked, not assumed: after the first push, the full 9-way OS × Python matrix (ubuntu/windows/macos × 3.11/3.12/3.13) passed on the very first attempt, which is notable because **every line of this code had only ever been run on one Windows machine before that.** The one thing that did fail on the first CI run was a test asserting the literal wording of `https://example.com`'s page content — real external content this repo doesn't control had drifted slightly from what was seen testing locally; the underlying fetch worked correctly the whole time. Loosened to check structure instead of exact copy, verified against the live server, re-pushed, green on the second run.

- **`lint`** — `ruff check` + `bandit -r src/`, zero issues.
- **`test`** — the default + stress + security suites (this README's claims above) across all 9 OS/Python combinations.
- **`test-network`** — the real-server tests (`mcp-server-fetch`, `github-mcp-server` via `npx`), non-blocking since they depend on external services this repo doesn't control.
- **`test-a2a`** — the real A2A adapter tests against `tests/fixtures/reverse_text_agent.py`; non-blocking until it's proven stable across a few runs (real subprocess startup timing varied 3–28s locally under heavy session load, so CI timing hasn't been fully characterized yet).
- **`build`** — `python -m build`, then installs the actual built wheel (not `pip install -e .`) into a clean environment and runs `tf --help` / `tf validate` against it — the real distribution path, not just the dev path.

## Repository layout

```
thinkingfabric/
├── README.md
├── LICENSE                         # Apache-2.0, matching pyproject.toml
├── WHITEPAPER.md
├── VISION.md
├── ROADMAP.md
├── ARCHITECTURE.md
├── pyproject.toml
├── .github/workflows/ci.yml        # lint + security scan + os/python test matrix + build verification
├── SPEC/
│   ├── capability.schema.json
│   └── behavior.schema.json
├── EXAMPLES/
│   ├── github-search-code.capability.yaml
│   ├── time-convert.capability.yaml
│   ├── web-fetch.capability.yaml
│   └── research-agent.behavior.yaml
├── src/thinkingfabric/            # the reference implementation (pip installable, `tf` CLI)
│   ├── schema.py                  # load + validate contracts against the bundled schema
│   ├── contract.py                # load contract files
│   ├── trust.py                   # computed Trust Score (security, benchmarks, history, signature)
│   ├── signing.py                 # real Ed25519 sign/verify
│   ├── history.py                 # real execution-outcome log feeding trust.py's history component
│   ├── profile.py                 # Capability Profile ("nutrition label") rendering
│   ├── registry.py                # RegistryBackend Protocol + LocalFileRegistry + _ContractIndex
│   ├── planner.py                 # ranks candidates, produces an Execution Trace
│   ├── runtime.py                 # ProtocolAdapter + McpStdioAdapter + A2aAdapter — least privilege, timeout-bounded
│   ├── behavior.py                # Behavior Contract: schema/risk-parity + BehaviorSession enforcement
│   ├── cli.py                     # the `tf` command (validate/inspect/publish/list/search/plan/run/benchmark/keygen/sign/verify/behavior)
│   ├── _yaml.py                   # fast + verified-safe YAML loading
│   └── schemas/{capability,behavior}.schema.json   # bundled copies of SPEC/, kept in sync (tested)
├── tests/                         # pytest, zero mocked MCP/A2A calls
│   ├── test_security.py           # env allowlist, timeout+cleanup, no shell, no unsafe YAML, ReDoS
│   ├── test_signing.py            # real sign/verify/tamper-detection round trips
│   ├── test_history.py            # execution log recording + success-rate computation
│   ├── test_behavior.py           # Behavior Contract schema/risk-parity/BehaviorSession enforcement
│   ├── test_a2a.py                # real A2A adapter tests (marker: a2a)
│   └── fixtures/reverse_text_agent.py   # minimal real A2A agent (official a2a-sdk), test-only
└── Thinkingfabric_prd_volumes_archive.md   # earlier 18-volume exploratory draft, kept for reference
```

`RFC/`, `SDK/` (other languages), and a hosted `MARKETPLACE/` will be added as each subsystem's work actually starts (per `ROADMAP.md`) — no point scaffolding empty folders before there's anything to put in them.

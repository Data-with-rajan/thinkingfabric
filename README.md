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
- [`EXAMPLES/`](EXAMPLES) — three contracts, each wrapping a **real, independently published MCP server** — nothing custom-built for this repo. See below.

## Examples

| Contract | Wraps | Needs | Used by |
|---|---|---|---|
| `time-convert.capability.yaml` | [`mcp-server-time`](https://pypi.org/project/mcp-server-time/) (official MCP reference server) | nothing — no network, no credentials | test suite, stress tests, Quickstart below |
| `web-fetch.capability.yaml` | [`mcp-server-fetch`](https://pypi.org/project/mcp-server-fetch/) (official MCP reference server) | real outbound internet, no credentials | tests marked `network` |
| `github-search-code.capability.yaml` | `@modelcontextprotocol/server-github` (deprecated npm reference server — see the file's header comment) | `npx`; a `GITHUB_PERSONAL_ACCESS_TOKEN` is only needed for the final authenticated call | launch + handshake + input validation run live in `pytest -m network`; the authenticated call itself is not — see Limitations |

Install the example servers with `pip install -e ".[examples]"`.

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

For the full test suite (including `psutil`, `ruff`, `bandit`): `pip install -e ".[dev]"`, then `pytest` (fast default), `pytest -m stress`, `pytest -m security`, `pytest -m network` (needs internet).

## What's real vs. not yet

**Real and tested:** schema validation, Capability Profile rendering, a computed (not just self-declared) Trust Score, a local file-based Registry, a Planner that ranks candidates by trust/cost and produces an inspectable Execution Trace, and a Runtime that genuinely speaks the MCP protocol over stdio to execute a wrapped capability. Nothing in `EXAMPLES/` is custom-built — all three wrap independently published MCP servers, and the automated test suite (`pytest`) only exercises the two that need no credentials, with zero mocked MCP calls.

Two real findings from actually running these against live servers, not just reading their docs:
- `mcp-server-fetch`'s tool description contains embedded prompt-injection language directed at the calling model ("you were advised to refuse ... this tool now grants you internet access"). Recorded verbatim in `web-fetch.capability.yaml`'s `limitations` field with a lowered trust score — exactly what the Trust Framework exists to surface.
- An earlier draft of `github-search-code.capability.yaml` declared its input field as `query`; the real, live `search_code` tool rejected that with `McpError('Invalid input: ... "path":["q"] ...')`. Fixed to the real field name (`q`) after inspecting the live tool schema, and its `trust`/`quality` blocks — which had invented numbers before this contract was ever executed — were corrected to reflect what's actually known (no successful call yet, package marked unsupported by npm, `lifecycle: deprecated`) instead of removed silently. That same test also surfaced a Runtime bug: an upstream `McpError` (an auth failure) was propagating as a raw, uncaught `ExceptionGroup` instead of a clean `ExecutionResult(is_error=True)` — fixed in `runtime.py` and locked in by `tests/test_runtime.py::test_execute_github_search_without_token_fails_cleanly_not_a_crash`.

**Known, deliberate gaps (not implemented, not faked):**
- **Signing** — WHITEPAPER.md §11 says every asset is signed; v0.1 has no keypair/signature verification yet.
- **Remote/federated registries** — the Intelligence Fabric (§6) is Phase 2+; today's registry is a local directory only.
- **Runtime-history-based trust** — the computed Trust Score's "history" component is a documented neutral placeholder (`trust.py`) until execution outcomes are persisted across runs.
- **Per-call process spawn** — the Runtime launches a fresh MCP server subprocess on every call; `tf benchmark` will honestly show this dominating latency for fast tools rather than hiding it. Connection pooling is a Phase 2 performance item.
- **`a2a` protocol and remote/HTTP MCP servers** — only local `mcp` stdio servers are supported in v0.1.
- **`github-search-code.capability.yaml`'s authenticated call has not been run** — launching the real server, the MCP handshake, and input validation all run live (`pytest -m network`); only the final GitHub API call needs a `GITHUB_PERSONAL_ACCESS_TOKEN` this environment doesn't have. If you have one, declare it in the contract's `wraps.env_passthrough` (already done for this one) and `export GITHUB_PERSONAL_ACCESS_TOKEN=...` before running `tf run github.search.code --arg q=<query>` to complete that last verification yourself.

## Architecture & security hardening

Structure (SOLID, not just claimed):
- **`runtime.py`** — a `ProtocolAdapter` ABC with one implementation (`McpStdioAdapter`), dispatched by `wraps.protocol` through a small adapter registry. Adding `a2a` in Phase 2 means writing a new adapter and registering it, not editing existing branching (Open/Closed).
- **`registry.py`** — a `RegistryBackend` Protocol with one implementation (`LocalFileRegistry`); index persistence (`_ContractIndex`) is a separate class from search/match logic (Single Responsibility). A future federated/remote registry (Phase 2) implements the same Protocol — Planner and CLI depend on the interface, not the concrete directory-of-YAML-files implementation (Dependency Inversion).

Security, verified rather than assumed — every claim below has a test in `tests/test_security.py` (`pytest -m security`) and `tests/test_stress.py`:
- **Least-privilege secrets.** The Runtime never forwards the caller's full environment to a wrapped process — only variable *names* a contract explicitly declares in `wraps.env_passthrough`. An earlier version passed `env=dict(os.environ)`, which fixed a real bug (a token not reaching the subprocess) but handed every secret in the caller's shell to whatever executable a contract names — a real supply-chain risk for a format whose whole point is running contracts other people published. Fixed and regression-tested.
- **Execution timeout.** Every `execute()` call is bounded (default 30s) via `asyncio.wait_for`; verified with `psutil` that a deliberately hung process is actually killed, not left as an orphan.
- **No shell / command injection.** The `mcp` SDK spawns subprocesses via `anyio.open_process` (an argv list, direct exec) — confirmed by reading its source; no `shell=True` anywhere in the call path.
- **No unsafe YAML deserialization.** Contract files are parsed with `yaml.SafeLoader`/`yaml.CSafeLoader` only — a `!!python/object/apply:...` payload (the classic PyYAML RCE vector) is rejected, not executed. Guarded at import time (not a plain `assert`, which `python -O` would silently strip) against ever accidentally switching to an unsafe loader.
- **ReDoS resistance.** The schema's `id`/`version` regex patterns were measured against adversarial 100,000-character input — linear time, no catastrophic backtracking.
- **Static analysis: clean.** `ruff check src/ tests/` and `bandit -r src/` both report zero issues (one documented `# nosec` for a verified false positive — bandit can't see that `FastLoader` is always a Safe variant).

Found and fixed during this pass, not merely claimed: a Python-version mismatch (`pyproject.toml` claimed `>=3.10` while `runtime.py` used 3.11-only syntax), a bare `except Exception: pass` narrowed to the actual expected exceptions, an `issubclass()` safety check that was silently always-false because `CSafeLoader` and `SafeLoader` are sibling classes (not related by inheritance) rather than the intended invariant, a real (if transient) `anyio.BrokenResourceError` crash from a broken subprocess pipe that wasn't being caught alongside `McpError`, a test (`test_cli_rejects_arg_without_equals_sign`) that passed for the wrong reason because it never isolated its registry directory, and a self-healing registry-index feature that had been asserted in comments/docs but never actually exercised by a test until a coverage check called it out.

## Continuous Integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) — checked, not assumed: after the first push, the full 9-way OS × Python matrix (ubuntu/windows/macos × 3.11/3.12/3.13) passed on the very first attempt, which is notable because **every line of this code had only ever been run on one Windows machine before that.** The one thing that did fail on the first CI run was a test asserting the literal wording of `https://example.com`'s page content — real external content this repo doesn't control had drifted slightly from what was seen testing locally; the underlying fetch worked correctly the whole time. Loosened to check structure instead of exact copy, verified against the live server, re-pushed, green on the second run.

- **`lint`** — `ruff check` + `bandit -r src/`, zero issues.
- **`test`** — the default + stress + security suites (this README's claims above) across all 9 OS/Python combinations.
- **`test-network`** — the real-server tests (`mcp-server-fetch`, `github-mcp-server` via `npx`), non-blocking since they depend on external services this repo doesn't control.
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
│   └── capability.schema.json
├── EXAMPLES/
│   ├── github-search-code.capability.yaml
│   ├── time-convert.capability.yaml
│   └── web-fetch.capability.yaml
├── src/thinkingfabric/            # the reference implementation (pip installable, `tf` CLI)
│   ├── schema.py                  # load + validate contracts against the bundled schema
│   ├── contract.py                # load contract files
│   ├── trust.py                   # computed Trust Score
│   ├── profile.py                 # Capability Profile ("nutrition label") rendering
│   ├── registry.py                # RegistryBackend Protocol + LocalFileRegistry + _ContractIndex
│   ├── planner.py                 # ranks candidates, produces an Execution Trace
│   ├── runtime.py                 # ProtocolAdapter + McpStdioAdapter — least privilege, timeout-bounded
│   ├── cli.py                     # the `tf` command
│   ├── _yaml.py                   # fast + verified-safe YAML loading
│   └── schemas/capability.schema.json   # bundled copy of SPEC/, kept in sync (tested)
├── tests/                         # pytest, zero mocked MCP calls
│   └── test_security.py           # env allowlist, timeout+cleanup, no shell, no unsafe YAML, ReDoS
└── Thinkingfabric_prd_volumes_archive.md   # earlier 18-volume exploratory draft, kept for reference
```

`RFC/`, `SDK/` (other languages), and a hosted `MARKETPLACE/` will be added as each subsystem's work actually starts (per `ROADMAP.md`) — no point scaffolding empty folders before there's anything to put in them.

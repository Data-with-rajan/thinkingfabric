# ThinkingFabric

**Describe Intelligence Once. Execute Anywhere.**

An open operating system for portable intelligence — packaging, discovering, composing, executing, trusting, governing, and monetizing AI capabilities across any compliant runtime.

**Status:** Founder Draft — Phase 1 in progress. A real, working, tested reference implementation exists (see Quickstart); it is not yet a distributed, multi-tenant, production platform — see Limitations.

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
- **`github-search-code.capability.yaml`'s authenticated call has not been run** — launching the real server, the MCP handshake, and input validation all run live (`pytest -m network`); only the final GitHub API call needs a `GITHUB_PERSONAL_ACCESS_TOKEN` this environment doesn't have. If you have one, `export GITHUB_PERSONAL_ACCESS_TOKEN=...` and rerun `tf run github.search.code --arg q=<query>` to complete that last verification yourself — this was checked concretely: the Runtime passes your full shell environment through to the wrapped process (see `runtime.py`), verified by swapping in a deliberately invalid token and watching the live server's error change from "Requires authentication" to "Bad credentials," proving the value actually arrives.

## Repository layout

```
thinkingfabric/
├── README.md
├── WHITEPAPER.md
├── VISION.md
├── ROADMAP.md
├── ARCHITECTURE.md
├── pyproject.toml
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
│   ├── registry.py                # local file-based Registry
│   ├── planner.py                 # ranks candidates, produces an Execution Trace
│   ├── runtime.py                 # real MCP stdio Runtime (official `mcp` SDK)
│   ├── cli.py                     # the `tf` command
│   └── schemas/capability.schema.json   # bundled copy of SPEC/, kept in sync (tested)
├── tests/                         # pytest, zero mocked MCP calls
└── Thinkingfabric_prd_volumes_archive.md   # earlier 18-volume exploratory draft, kept for reference
```

`RFC/`, `SDK/` (other languages), and a hosted `MARKETPLACE/` will be added as each subsystem's work actually starts (per `ROADMAP.md`) — no point scaffolding empty folders before there's anything to put in them.

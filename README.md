# ThinkingFabric

[![CI](https://github.com/Data-with-rajan/thinkingfabric/actions/workflows/ci.yml/badge.svg)](https://github.com/Data-with-rajan/thinkingfabric/actions/workflows/ci.yml)

**Describe Intelligence Once. Execute Anywhere.**

An open operating system for portable intelligence — packaging, discovering, composing, executing, trusting, governing, and monetizing AI capabilities across any compliant runtime.

**Status:** Founder Draft — Phase 1 in progress. A real, working, tested reference implementation exists (see Quickstart), packaged as an installable wheel with a passing CI matrix across Linux/Windows/macOS; it is not yet a distributed, multi-tenant, production platform — see [`ARCHITECTURE.md`](ARCHITECTURE.md) for the full "what's real vs. not yet" accounting.

## The ThinkingFabric Stack

One picture, top to bottom — what a request actually passes through:

```
        Capability Contract        "what can this tool do?"
                │
        Behavior Contract          "how may an agent use it?"
                │
        Execution Contract         "how should this one run go, and did it?"
                │
             Planner                ranks candidates by trust/cost/permissions
                │
             Runtime                least-privilege, timeout-bounded execution
                │
          ┌─────┴─────┐
          ▼           ▼
         MCP          A2A            the two wire protocols actually spoken today
          │           │
          └─────┬─────┘
                ▼
          Models / Tools
```

Everything above the Planner is a contract (a YAML file, schema-validated); everything below it is code that reads those contracts. All three contract types are real today — see [`DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md#the-contract-stack-in-code).

## Start here

- [`WHITEPAPER.md`](WHITEPAPER.md) — the canonical definition of ThinkingFabric. Read this first.
- [`VISION.md`](VISION.md) — the one-page version of the whitepaper.
- [`ARCHITECTURE.md`](ARCHITECTURE.md) — system diagrams, building blocks, what's real vs. conceptual.
- [`SECURITY.md`](SECURITY.md) — permission enforcement, hardening, and real security-testing findings.
- [`DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md) — module-by-module map of the code, CLI reference.
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — dev setup, running the test suite, CI, adding examples.
- [`ROADMAP.md`](ROADMAP.md) — phases and success metrics, updated as we go.
- [`SPEC/capability.schema.json`](SPEC/capability.schema.json) / [`SPEC/behavior.schema.json`](SPEC/behavior.schema.json) — the two contract schemas.

## Examples

| Contract | Wraps | Needs | Used by |
|---|---|---|---|
| `time-convert.capability.yaml` | [`mcp-server-time`](https://pypi.org/project/mcp-server-time/) (official MCP reference server) | nothing — no network, no credentials | test suite, stress tests, Quickstart below |
| `web-fetch.capability.yaml` | [`mcp-server-fetch`](https://pypi.org/project/mcp-server-fetch/) (official MCP reference server) | real outbound internet, no credentials | tests marked `network` |
| `github-search-code.capability.yaml` | `@modelcontextprotocol/server-github` (deprecated npm reference server) | `npx`; a `GITHUB_PERSONAL_ACCESS_TOKEN` for the final authenticated call | launch + handshake + input validation run live in `pytest -m network` |
| `research-agent.behavior.yaml` | restricts an agent to exactly the two capabilities above | both published in the registry first | `tf behavior validate/inspect/run` |
| `time-convert-run.execution.yaml` | pins down one specific `time.convert` call with a cost/latency/trust budget and an output schema | `time-convert` published first | `tf execution validate/inspect/run` |

Install the example servers with `pip install -e ".[examples]"`. Nothing here is custom-built for this repo — every wrapped server is real and independently published.

## Quickstart

```bash
pip install -e ".[examples]"

# validate a contract against the schema, then render its "nutrition label"
tf validate EXAMPLES/time-convert.capability.yaml
tf inspect EXAMPLES/time-convert.capability.yaml

# publish it to your local registry (default: ~/.thinkingfabric/registry)
tf publish EXAMPLES/time-convert.capability.yaml
tf publish EXAMPLES/github-search-code.capability.yaml

# search, then let the Planner pick the best match under constraints
tf plan time.convert --min-trust 50

# actually execute it — real MCP stdio, real tool, via the official `mcp` SDK
tf run time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata

# measure real latency against the contract's declared figures
tf benchmark time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=UTC --runs 5

# sign and verify a contract (Ed25519)
tf keygen --name mykey
tf sign EXAMPLES/time-convert.capability.yaml --key ~/.thinkingfabric/keys/mykey.pem --out /tmp/signed.yaml
tf verify /tmp/signed.yaml

# a Behavior Contract restricts which capabilities/permissions/budget an agent gets
tf behavior validate EXAMPLES/research-agent.behavior.yaml --registry-dir ~/.thinkingfabric/registry
tf behavior run EXAMPLES/research-agent.behavior.yaml time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata

# an Execution Contract pins down one specific run's arguments/budget, then
# checks the real output against a declared JSON Schema
tf execution validate EXAMPLES/time-convert-run.execution.yaml --registry-dir ~/.thinkingfabric/registry
tf execution run EXAMPLES/time-convert-run.execution.yaml --registry-dir ~/.thinkingfabric/registry
```

`github.search.code` requires explicit permission grants (`--allow-permission internet --allow-permission github`) before the Planner will select it — see [`SECURITY.md`](SECURITY.md#permission-enforcement) for why and how that gate works.

For the full test suite: `pip install -e ".[dev]"`, then see [`CONTRIBUTING.md`](CONTRIBUTING.md) for the marker-gated `pytest` invocations (`stress`/`security`/`network`/`a2a`).

## License

Apache-2.0 — see [`LICENSE`](LICENSE).

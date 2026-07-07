# ThinkingFabric

[![CI](https://github.com/Data-with-rajan/thinkingfabric/actions/workflows/ci.yml/badge.svg)](https://github.com/Data-with-rajan/thinkingfabric/actions/workflows/ci.yml)

**Describe Intelligence Once. Execute Anywhere.**

An open operating system for portable intelligence — packaging, discovering, composing, executing, trusting, governing, and monetizing AI capabilities across any compliant runtime.

**Status:** Founder Draft — Phase 1 in progress. A real, working, tested reference implementation exists (see Quickstart), packaged as an installable wheel with a passing CI matrix across Linux/Windows/macOS; it is not yet a distributed, multi-tenant, production platform — see [`ARCHITECTURE.md`](ARCHITECTURE.md) for the full "what's real vs. not yet" accounting.

## The ThinkingFabric Principles

```
Intelligence is portable.
Intelligence is declarative.
Intelligence is composable.
Intelligence is observable.
Intelligence is verifiable.
Intelligence is vendor-neutral.
Intelligence is open by default.
```

Each of these maps to something concretely built, not just claimed — see [`WHITEPAPER.md §4`](WHITEPAPER.md#4-the-thinkingfabric-principles) for the full elaboration.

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

Everything above the Planner is a contract (a YAML file, schema-validated); everything below it is code that reads those contracts. All four contract types are real today — see [`DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md#the-contract-stack-in-code).

## Start here

- [`WHITEPAPER.md`](WHITEPAPER.md) — the canonical definition of ThinkingFabric. Read this first.
- [`VISION.md`](VISION.md) — the one-page version of the whitepaper.
- [`ARCHITECTURE.md`](ARCHITECTURE.md) — system diagrams, building blocks, what's real vs. conceptual.
- [`SECURITY.md`](SECURITY.md) — permission enforcement, hardening, and real security-testing findings.
- [`DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md) — module-by-module map of the code, CLI reference.
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — dev setup, running the test suite, CI, adding examples.
- [`ROADMAP.md`](ROADMAP.md) — phases and success metrics, updated as we go.
- [`SPEC/capability.schema.json`](SPEC/capability.schema.json) / [`SPEC/behavior.schema.json`](SPEC/behavior.schema.json) / [`SPEC/execution.schema.json`](SPEC/execution.schema.json) / [`SPEC/swarm.schema.json`](SPEC/swarm.schema.json) — the four contract schemas.

## Examples

| Contract | Wraps | Needs | Used by |
|---|---|---|---|
| `time-convert.capability.yaml` | [`mcp-server-time`](https://pypi.org/project/mcp-server-time/) (official MCP reference server) | nothing — no network, no credentials | test suite, stress tests, Quickstart below |
| `web-fetch.capability.yaml` | [`mcp-server-fetch`](https://pypi.org/project/mcp-server-fetch/) (official MCP reference server) | real outbound internet, no credentials | tests marked `network` |
| `github-search-code.capability.yaml` | `@modelcontextprotocol/server-github` (deprecated npm reference server) | `npx`; a `GITHUB_PERSONAL_ACCESS_TOKEN` for the final authenticated call | launch + handshake + input validation run live in `pytest -m network` |
| `git-status.capability.yaml` / `git-log.capability.yaml` | [`mcp-server-git`](https://pypi.org/project/mcp-server-git/) (official MCP reference server) | nothing — no network, no credentials, no fixed launch config (repo_path is a per-call argument) | test suite (runs against this very repo's `.git`) |
| `research-agent.behavior.yaml` | restricts an agent to exactly time-convert and github-search-code | both published in the registry first | `tf behavior validate/inspect/run` |
| `research-agent-delegate.behavior.yaml` | delegates from `research-agent.behavior.yaml`, narrowed to just time-convert with no permissions | `research-agent.behavior.yaml` in the same directory | `tf behavior validate/inspect` (delegation subset check) |
| `time-convert-run.execution.yaml` | pins down one specific `time.convert` call with a cost/latency/trust budget and an output schema | `time-convert` published first | `tf execution validate/inspect/run` |

Install the example servers with `pip install -e ".[examples]"`. Nothing here is custom-built for this repo — every wrapped server is real and independently published.

## Quickstart

```bash
pip install -e ".[examples]"

# validate a contract against the schema, then render its "nutrition label"
tf validate EXAMPLES/time-convert.capability.yaml
tf inspect EXAMPLES/time-convert.capability.yaml

# publish it to your local registry (default: ~/.thinkingfabric/registry), then
# let the Planner pick the best match under constraints
tf publish EXAMPLES/time-convert.capability.yaml
tf plan time.convert --min-trust 50

# actually execute it — real MCP stdio, real tool, via the official `mcp` SDK
tf run time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata
```

That's the golden path. Signing, permission enforcement, benchmarking, the Behavior/Execution/Swarm Contract layers (the last one coordinates multiple agent sessions in a real pipeline, with one agent's real output feeding another's real input), multi-hop, signable Behavior Contract delegation (`delegation.delegated_from` — a delegate's allowed capabilities/permissions must be a genuine subset of its delegator's, enforced transitively; `tf behavior sign/verify` catches a signed parent tampered with after signing), a real HTTP registry server you can point the CLI at with `--registry-url` (the Intelligence Fabric's first real slice), real memory/CPU-time sandboxing via `wraps.resource_limits` (enforced on Linux/Windows/macOS, the last via a real RSS-polling watchdog), a real dependency graph (`tf graph show`), real semantic search (`tf search --semantic`, genuine local embeddings, no API key), natural-language capability routing (`tf ask "<free text>"` — a real LLM call via OpenRouter, verified against the registry and the target capability's own schema before anything executes), signed Tool Receipts (`tf run --sign-receipt`, `tf receipts chain/verify` — a lightweight, chained attestation per call, not a full ZK proof), a generated, signable, diffable AI-BOM (`tf bom show`/`tf bom diff`, CycloneDX-shaped), real evaluation engineering (`tf eval validate/run` — genuinely measures capability correctness or `tf ask`'s routing accuracy against labeled test cases, and can write the real measured score into `quality.benchmarks`, a real input to the computed Trust Score), an aggregated Capability Passport (`tf passport show` — one command answering "can I trust this?" instead of five), a signed Reproducibility Manifest (`tf repro freeze`/`tf repro replay` — freezes exactly what one real call did so it can be checked against months later, catching both contract drift and output drift), and a real Capability Compiler slice (`tf compile --target langchain` — generates a working LangChain tool stub from a published capability, verified with a real import-and-invocation test) each have a worked example and a runnable walkthrough in [`DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md#full-command-walkthrough) — same commands, just moved out of this file to keep it a short overview.

For the full test suite: `pip install -e ".[dev]"`, then see [`CONTRIBUTING.md`](CONTRIBUTING.md) for the marker-gated `pytest` invocations (`stress`/`security`/`network`/`a2a`).

## License

Apache-2.0 — see [`LICENSE`](LICENSE).

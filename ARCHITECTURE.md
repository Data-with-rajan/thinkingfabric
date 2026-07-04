# ThinkingFabric — Architecture

*Full context lives in [`WHITEPAPER.md §5–6, §14`](WHITEPAPER.md#5-system-overview). This file is the living engineering-facing companion — expect it to get more precise (real schemas, real service boundaries) as Phase 1 is actually built, while the whitepaper stays the stable narrative.*

## At a Glance

```
Developer
      │
      ▼
ThinkingFabric CLI
      │
      ▼
Registry
      │
      ▼
Planner
      │
      ▼
Execution Engine
      │
      ▼
Runtime
      │
      ▼
Models / Tools
      │
      ▼
Results
```

## Detailed Execution Flow

```
User Intent
      │
      ▼
Planner
      │
Execution Contract
      │
Execution Engine
      │
Runtime Kernel
      │
Infrastructure
      │
Tools / Models / Connectors
```

## Reference Architecture

Core services: Identity, Registry, Planner, Execution Engine, Runtime, Marketplace, Trust, Analytics, Billing, Policy, Search.

All services are modular and event-driven.

## Capability Graph

```
Capability Graph
      │
      ▼
   Search
      │
      ▼
Dependencies
      │
      ▼
Composition
      │
      ▼
  Planner
      │
      ▼
 Execution
```

The semantic layer the Planner walks instead of matching keywords — relationships (depends-on, specializes, composes) are first-class, not folders.

## Intelligence Fabric

```
       Planner
          │
          ▼
Intelligence Fabric
          │
   ┌──────┼──────┐
   ▼      ▼      ▼
Registry Registry Registry
   A       B       C
          │
          ▼
   Choose Best Asset
```

Federation across independent registries — no registry is authoritative, all speak the same protocol.

## Trust Score

```
                Trust Score
                     │
   ┌───────┬─────────┼─────────┬───────────┐
   ▼       ▼         ▼         ▼           ▼
Security Benchmarks Runtime  Community  Publisher    Certification
                    History             Reputation
```

## Intelligence Asset Lifecycle

```
Create → Validate → Benchmark → Sign → Publish → Discover → Install → Execute → Observe → Improve → Republish
```

This lifecycle is the primary mental model for every tool and API in the platform — analogous to a container image's build/push/pull/run lifecycle.

## Developer Journey

```
Developer → Install CLI → Create Asset → Validate → Benchmark → Sign → Publish → Execute → Improve
```

## Enterprise Journey

```
Enterprise → Private Registry → Governance → Deploy Runtime → Policies → Audit → Billing
```

## Building Blocks

Marked against what actually exists in `src/thinkingfabric/` today — see README.md "What's real vs. not yet" for the full accounting. This list mixes built and conceptual items; previously nothing here distinguished them, which was a real documentation gap, not just an oversight.

- ✅ **Capability Contract** — `schema.py` + [`SPEC/capability.schema.json`](SPEC/capability.schema.json). Real, validated, tested.
- ✅ **Capability Profile** — `profile.py`. Real, rendered by `tf inspect`/`tf search`.
- ✅ **Planner** — `planner.py`. Real: ranks candidates by computed trust/cost, produces an `ExecutionTrace`.
- ✅ **Execution Trace** — `planner.py::ExecutionTrace`. Real, not just a concept — every `tf plan`/`tf run` call produces one.
- ✅ **Runtime Kernel** — `runtime.py`: `ProtocolAdapter` + `McpStdioAdapter` + `A2aAdapter`. Real, least-privilege, timeout-bounded.
- ✅ **Trust Framework** — `trust.py`. Real: security review, publisher-verified, benchmarks, signature validity, and (once a capability has run) real execution history — not the popularity-based trust this framework explicitly rejects.
- ✅ **Behavior Contract** — `behavior.py` + [`SPEC/behavior.schema.json`](SPEC/behavior.schema.json). Real: `tf behavior validate/inspect/run`, and `BehaviorSession` enforces `tools.allowed_capabilities`, `execution.max_tool_calls`/`timeout_seconds`/`allowed_permissions`, `risk.risk_level` (checked against every allowed capability's implied risk at construction), and `governance.hitl_required` — see the module's docstring for which of its declared fields (mission, ethics, memory_policy, data_residency, require_sandbox, logging_required) are enforced vs. declared-only. Concept credited to [UTCD](https://github.com/Data-with-rajan/UTCD)'s "Agent Behavior Contract" layer.
- ⚠️ **Intelligence Assets** — the *shape* (a Capability Contract file) is real; the broader taxonomy (Knowledge Packs, Policy Packs, Memory Packs, Connectors, Validators, Templates as distinct asset *types*) is conceptual only — only the Capability Contract type exists in code.
- ⚠️ **Execution Engine** — what's real is direct execution via a `ProtocolAdapter` (single call, or `execute_batch` for repeated calls to one contract). The elaborate version described here — DAG scheduling, parallel task graphs, checkpointing, retry policies — is **not implemented**; there is no execution graph or scheduler.
- ⚠️ **Execution Contract** — as its own distinct, persisted object (outcome + capabilities + policies + budget) — **not implemented**. What exists informally: the CLI's `--max-cost`/`--min-trust` flags and the arguments dict passed to `execute()`.
- ❌ **Capability Graph** — **not implemented**. What exists instead: simple dot-hierarchy string-prefix matching in `registry.py` (`github.search` matches `github.search.code`) — real, tested, but not a graph; no relationships (depends-on, specializes, composes), no traversal, no similarity scoring.
- ❌ **Intelligence Fabric** — **not implemented**. No federation protocol, no multi-registry synchronization; today's registry is a single local directory. Documented as Phase 2 in ROADMAP.md.
- ❌ **Marketplace / Enterprise Governance / Billing** (Enterprise Journey above) — **not implemented**. No code exists for any of these; Phase 3/4 in ROADMAP.md.

## Reference Example

[`EXAMPLES/`](EXAMPLES) has three worked Capability Contracts, each wrapping a real, independently published MCP server — [`time-convert`](EXAMPLES/time-convert.capability.yaml) and [`web-fetch`](EXAMPLES/web-fetch.capability.yaml) need no credentials and are what the test suite actually executes; [`github-search-code`](EXAMPLES/github-search-code.capability.yaml) needs a GitHub token. Start from whichever is closest to what you're wrapping.

[`research-agent.behavior.yaml`](EXAMPLES/research-agent.behavior.yaml) is a worked Behavior Contract restricting an agent to exactly `time-convert` and `github-search-code`, with its `risk_level` set to the honest minimum (`medium`) that both capabilities' implied risk allows — see the comments in the file for why `low` would fail `tf behavior validate`.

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

- **Intelligence Assets** — the universal distributable unit (Packages, Knowledge Packs, Policy Packs, Memory Packs, Connectors, Validators, Templates).
- **Capability Contract** — what an asset can do, inputs, outputs, constraints, quality guarantees, dependencies. Schema: [`SPEC/capability.schema.json`](SPEC/capability.schema.json).
- **Capability Profile** — the human-readable "nutrition label" rendering of a Capability Contract.
- **Execution Contract** — desired outcome, selected capabilities, runtime requirements, policies, budget, validation rules.
- **Planner** — converts intent into execution plans.
- **Execution Engine** — orchestrates scheduling, dependencies, parallelism, recovery, checkpointing.
- **Execution Trace** — the recorded sequence of Planner decisions and validation outcomes behind every result.
- **Runtime Kernel** — executes assets safely: isolation, memory injection, knowledge loading, policy enforcement, tool execution.
- **Capability Graph** — the semantic discovery/composition layer (see above).
- **Intelligence Fabric** — federates registries, trust, discovery, and synchronization across independent implementations (see above).
- **Trust Framework** — computes a Trust Score from security, benchmarks, runtime history, certifications, publisher reputation (see above).

## Reference Example

[`EXAMPLES/`](EXAMPLES) has three worked Capability Contracts, each wrapping a real, independently published MCP server — [`time-convert`](EXAMPLES/time-convert.capability.yaml) and [`web-fetch`](EXAMPLES/web-fetch.capability.yaml) need no credentials and are what the test suite actually executes; [`github-search-code`](EXAMPLES/github-search-code.capability.yaml) needs a GitHub token. Start from whichever is closest to what you're wrapping.

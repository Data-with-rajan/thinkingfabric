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

Core services: Identity, Registry, Planner, Execution Engine, Runtime, Intelligence Exchange, Trust, Analytics, Billing, Policy, Search.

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

**Not built** — a single local `LocalFileRegistry` directory is all that exists today (see "Building Blocks" below); this is the Phase 2 federation layer, drawn here in full because it's the one diagram that explains why this project is meant to be infrastructure rather than one more per-vendor registry:

```
                    Planner
                       │
                       ▼
              Intelligence Fabric
                       │
     ┌──────┬──────┬──────┬───────────┬────────────┐
     ▼      ▼      ▼      ▼           ▼            ▼
Registry Registry Registry Intelligence  Enterprise  Government
   A       B       C        Exchange      Registry    Registry
     │      │      │           │            │            │
     └──────┴──────┴───────────┴────────────┴────────────┘
                       │
                       ▼
                Choose Best Asset
```

Federation across independent registries — no registry is authoritative, all speak the same protocol (the `RegistryBackend` Protocol `registry.py` already defines; only `LocalFileRegistry` implements it today). A hosted Intelligence Exchange, a private enterprise registry, and a government/regulated-industry registry are all just more implementations of that same interface, not special cases — that uniformity is what makes federation possible at all instead of needing bespoke integration per registry type.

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
- ✅ **Trust Framework** — `trust.py`. Real: security review, publisher-verified, benchmarks, signature validity, and (once a capability has run) real execution history — not the popularity-based trust this framework explicitly rejects. The `benchmarks` component (25% weight) has existed since Phase 1 but had no tooling to generate it from a real measurement until `eval.py` (see "Eval Suite" below) — before that, `quality.benchmarks[].score` was exactly as self-declared as `trust.score` itself, just with a different name.
- ✅ **Behavior Contract** — `behavior.py` + [`SPEC/behavior.schema.json`](SPEC/behavior.schema.json). Real: `tf behavior validate/inspect/run`, and `BehaviorSession` enforces `tools.allowed_capabilities`, `execution.max_tool_calls`/`timeout_seconds`/`allowed_permissions`, `risk.risk_level` (checked against every allowed capability's implied risk at construction), `governance.hitl_required`, and — new — `delegation.delegated_from`: a contract that declares itself a delegate of another one is checked to be a genuine narrowing (its resolved capabilities and declared permissions must each be a subset of its parent's, never wider), enforced transitively across multi-hop chains since validating a contract also recursively validates the parent it delegates from (`behavior.check_delegation`, `EXAMPLES/research-agent-delegate.behavior.yaml`). Behavior Contracts can also be signed now (`tf behavior sign/verify`, same Ed25519 mechanism as Capability Contracts) — `behavior.check_signature` rejects any signed contract loaded as a delegation parent whose signature no longer matches its content, catching post-signing tampering; `EXAMPLES/research-agent.behavior.yaml` ships genuinely signed to demonstrate this. See the module's docstring for which remaining declared fields (mission, ethics, memory_policy, data_residency, logging_required) stay declared-only. Concept credited to [UTCD](https://github.com/Data-with-rajan/UTCD)'s "Agent Behavior Contract" layer.
- ✅ **Execution Contract** — `execution_contract.py` + [`SPEC/execution.schema.json`](SPEC/execution.schema.json). Real: `tf execution validate/inspect/run`. Resolves `intent.capability_id` via an exact registry lookup (not the Planner's fuzzy search), checks `constraints.max_cost_usd`/`min_trust` before executing, executes for real, then checks the measured latency against `constraints.max_latency_ms` and the actual output against `validation.output_schema` — every field in the schema has a real enforcement path, unlike Behavior Contract's declared-only subset.
- ✅ **Swarm Contract** — `swarm.py` + [`SPEC/swarm.schema.json`](SPEC/swarm.schema.json). Real: `tf swarm validate/inspect/run`. Coordinates multiple named `BehaviorSession`s (one per declared agent, each independently governed) into a fixed, declared pipeline; `{{step_name.field.path}}` placeholders thread one step's real execution output into a later step's real arguments — verified end to end with two real agent sessions and a genuine value handoff (`EXAMPLES/time-relay.swarm.yaml`). This is fixed pipeline sequencing, not autonomous multi-agent coordination — no agent decides its own next step; see `swarm.py`'s module docstring for that boundary.
- ⚠️ **Intelligence Assets** — the *shape* (a Capability Contract file) is real; the broader taxonomy (Knowledge Packs, Policy Packs, Memory Packs, Connectors, Validators, Templates as distinct asset *types*) is conceptual only — only the Capability Contract type exists in code.
- ⚠️ **Execution Engine** — what's real is direct execution via a `ProtocolAdapter` (single call, or `execute_batch` for repeated calls to one contract). The elaborate version described here — DAG scheduling, parallel task graphs, checkpointing, retry policies — is **not implemented**; there is no execution graph or scheduler.
- ⚠️ **Resource-Limit Sandboxing** — `sandbox.py` + `wraps.resource_limits`. CPU-time caps are real and verified via CI to kill an over-budget process on Linux, macOS, and Windows. Memory caps are real and verified on all three too, now: Linux via `ulimit -v`, Windows via Job Objects (pywin32, process located by PID via psutil since the `mcp` SDK never exposes it), and macOS via a real RSS-polling watchdog (`sandbox.watch_memory_macos`) that kills the process directly, since `ulimit -v` alone doesn't tie termination to the address-space limit on XNU (a real kernel characteristic found via CI, not a code bug — see SECURITY.md's table). Not full OS-level sandboxing either way — no network/filesystem containment.
- ⚠️ **Capability Graph** — `capability_graph.py` now walks the `dependencies` relationship for real: `missing_dependencies()` is a real Planner rejection reason (a candidate declaring a dependency on a capability that doesn't resolve in the registry is rejected, the same enforcement tier as cost/trust/permissions), `tf graph show <id>` renders the real dependency tree (Rich `Tree`, missing dependencies and cycles both flagged), and `detect_cycles()` does real DFS-based cycle detection. **Also real now**: `specializes` ("this is a more specific version of that") and `composes` ("this is built by combining these") — genuinely walkable via `build_specializes_graph()`/`build_composes_graph()`, rendered in their own sections of `tf graph show`, with `list_specializations()` doing the real reverse lookup ("what specializes this capability?"). Deliberately NOT a Planner rejection reason the way `dependencies` is: these are descriptive/taxonomic relationships, not a claim that execution will fail without the other capability existing — an unresolved target is flagged in `tf graph show`, not enforced at selection time (see the module's docstring for the reasoning). And: `semantic_search.py` + `tf search --semantic` — genuine embedding-based similarity (`fastembed`, ONNX Runtime, no PyTorch, no API key) between a natural-language query and a capability's `purpose` text, verified to actually discriminate semantically (a query about reading git commit history scores 0.798 similarity against `github.search.code`'s purpose vs. 0.505 against `time.convert`'s, despite zero shared words). What's still **not implemented**: no similarity scoring *between capabilities themselves* (only query-to-capability), and exact-id/prefix search (`tf search` without `--semantic`) still uses dot-hierarchy string matching rather than graph traversal.
- ⚠️ **Natural-Language Capability Routing** — `llm_planner.py` + `tf ask "<free text>"`. Real: a live LLM call (via OpenRouter, using a free-tier model by default) translates a natural-language request into a `capability_id` + `arguments`, verified against ground truth before anything executes — a `capability_id` the model invents that isn't in the registry's actual catalog is rejected, and `arguments` that fail that capability's own `inputs` JSON Schema are rejected too, both before `planner.plan()` is ever called. What actually executes still goes through the unmodified cost/trust/permission/dependency gates, exactly like `tf run` — `tf ask` only adds a translation step in front of the existing pipeline. The system prompt explicitly frames the capability catalog as untrusted data to read, never instructions to follow, which measurably reduces (verified against the real API with an adversarial `purpose` field, not just claimed) how often a malicious contract's `purpose` field can hijack routing — it does not eliminate the risk, since prompt framing is a mitigation against a probabilistic model, not a guarantee; the hallucination-guard checks above are what actually stop a hijacked decision from being *executed* regardless. **Not implemented**: multi-turn clarification (a query with no match just fails, it doesn't ask a follow-up question), and there's exactly one provider (`OpenRouterProvider`) — `LlmProvider` is a Protocol specifically so a second one could be added without touching `translate_query()`.
- ⚠️ **Eval Suite** — `eval.py` + [`SPEC/eval.schema.json`](SPEC/eval.schema.json) + `tf eval validate/run`. Real evaluation engineering: `kind: capability` executes each labeled test case's arguments for real against a target capability and checks the actual output against `expect_output_schema`; `kind: ask` routes each labeled query through `tf ask`'s real LLM router and checks the chosen `capability_id`/`arguments` against what's expected — a genuine, quantified accuracy number for a probabilistic component that previously only had a handful of manually-run examples in tests. `--update-contract` (kind: capability only) writes the real measured pass rate into that capability's own `quality.benchmarks`, verified to actually move the computed Trust Score (54 → 67 in a real before/after test, once a genuine score replaced the neutral no-evidence default) — closing the gap that field has had since Phase 1 with nothing populating it from real measurement. **Not implemented**: an eval-suite registry/publishing flow (suites are local files, like Execution Contracts), and no support yet for `kind: semantic_search` (ranking-quality evals for `tf search --semantic`) despite that being an equally natural fit.
- ⚠️ **Intelligence Fabric** — **first slice real**: `registry_server.py` (a real HTTP server, stdlib-only) + `registry_remote.py` (`RemoteRegistry`, a real `RegistryBackend` implementation) + `planner.plan(..., registry_backend=...)` proves the Planner genuinely works against a network registry, not just a local directory — `tf registry-server start` + `tf plan/run/publish/search --registry-url ...` are real, runnable commands. **Not implemented**: multi-registry federation (the diagram above's "no registry is authoritative" model — a Planner still talks to exactly one backend at a time), synchronization, or conflict resolution between registries. Documented as Phase 2 in ROADMAP.md; this is the first concrete step into it, not the whole thing.
- ⚠️ **Tool Receipts / Verifiable Execution** — `verification.py` + `tf run --sign-receipt`/`tf receipts chain|verify`. Real: a lightweight signed attestation (Ed25519, reusing `signing.py`'s key handling) over a hash of each call's arguments, a hash of its output, latency, and a timestamp, chained per capability@version so altering, reordering, or deleting an entry breaks every signature check after it — a practical alternative to full ZK-verified inference, whose proving overhead (10,000-100,000x plain inference) rules it out for interactive tool calls. `VerificationBackend` is a Protocol (`SignedLogVerification` is the one implementation shipped) specifically so a stronger mechanism (TEE attestation) could be added later without touching call sites. **Not implemented**: TEE attestation itself, and signing is opt-in per call (`--sign-receipt`), not automatic for every execution.
- ⚠️ **AI-BOM** — `bom.py` + `tf bom show <capability_id>`. Real: a generated, CycloneDX-shaped Bill of Materials built from a Capability Contract's existing `wraps`/`dependencies`/`license`/`publisher` fields plus two new, honestly-optional ones (`model_dependency`, `training_data_ref`) a publisher declares only if they actually apply — dependency resolution status (resolved/missing) reuses the exact check the Planner already enforces. Signable via `--sign` (reuses `signing.py`'s generic `sign_contract`/`verify_contract` unmodified — they operate on any dict with a `signature` field, not something schema-specific). Also diffable: `tf bom diff <old-bom.json> <capability_id>` regenerates today's BOM and compares it against a previously-generated/signed one, flagging real drift in `wraps`/`dependencies`/`license`/`model_dependency`/`training_data_ref` — the concrete difference between a BOM being inert documentation and something that actually gets checked against the current contract state. Real answer to a genuine gap: the G7 Cybersecurity Working Group published AI-BOM minimum elements in May 2026, and a recent security survey proposing an "Agent Bill of Materials" explicitly notes no tooling prototype exists yet. **Not implemented**: SPDX output (CycloneDX only), no automated verification that a declared `model_dependency`/`training_data_ref` is itself accurate (self-declared, same honesty caveat as `trust.*`), and `tf bom diff` catches metadata drift only — it cannot detect a wrapped server quietly behaving differently from what it declares at runtime, which would need real network/process monitoring of the spawned subprocess, a materially bigger feature than a document diff.
- ✅ **Capability Passport** — `passport.py` + `tf passport show <capability_id>`. Real, but computes nothing new: a pure aggregation layer over five already-real modules (`trust.compute_trust`, `bom.build_bom`, `capability_graph`'s dependency/specializes/composes resolution, `verification`'s Tool Receipt chain, `history.success_rate`), answering "can I trust this capability?" in one command instead of five.
- ✅ **Reproducibility Manifest** — `reproducibility.py` + [`SPEC/reproducibility.schema.json`](SPEC/reproducibility.schema.json) + `tf repro freeze/replay/validate/inspect`. Real: `tf repro freeze` executes a capability for real right now and signs a manifest pinning the exact capability@version, a hash of the Capability Contract's own content at that moment (`contract_hash`), the exact arguments, a hash of the exact output (`output_hash`, reusing `verification.content_hash`'s exact scheme), and — if the call was originally routed via `tf ask` — the exact model identifier and query, since an alias can silently repoint to a different model over time. `tf repro replay` re-executes against a frozen manifest months later and reports two independent things: whether the contract has drifted, and whether the output hash still matches — verified with real freeze/replay round trips against `time.convert`, including a case where tampered arguments genuinely produce a different real output and the mismatch is caught. **Not implemented**: replay reproducibility for `kind: ask`-routed calls isn't itself re-verified against the LLM router (the manifest records what the router chose, not a guarantee the same router would choose it again).
- ✅ **Capability Compiler** — `compiler.py` + `tf compile <capability_id> --target langchain`. Real, deliberately scoped to the smallest useful slice of the original "LLVM for AI" idea: one direction (Capability Contract → generated code, not the reverse) and one target framework (LangChain) — generates a working `@tool`-decorated Python function whose body calls back into `runtime.execute()`, verified with a real import-and-invocation test (`pytest -m compiler`) that the generated stub genuinely calls the real wrapped MCP server and returns the real result, not a fabricated example. **Not implemented**: any other target framework (CrewAI/Google ADK/AutoGen), the reverse direction, and multi-tool/whole-agent-graph translation — this compiles one capability at a time, the same unit every other command here operates on.
- ❌ **Intelligence Exchange / Enterprise Governance / Billing** (Enterprise Journey above) — **not implemented**. No code exists for any of these; Phase 3/4 in ROADMAP.md.

## Reference Example

[`EXAMPLES/`](EXAMPLES) has five worked Capability Contracts, each wrapping a real, independently published MCP server — [`time-convert`](EXAMPLES/time-convert.capability.yaml), [`web-fetch`](EXAMPLES/web-fetch.capability.yaml), [`git-status`](EXAMPLES/git-status.capability.yaml), and [`git-log`](EXAMPLES/git-log.capability.yaml) need no credentials and are what the test suite actually executes (the git ones run for real against this repo's own `.git`); [`github-search-code`](EXAMPLES/github-search-code.capability.yaml) needs a GitHub token. Start from whichever is closest to what you're wrapping.

[`research-agent.behavior.yaml`](EXAMPLES/research-agent.behavior.yaml) is a worked Behavior Contract restricting an agent to exactly `time-convert` and `github-search-code`, with its `risk_level` set to the honest minimum (`medium`) that both capabilities' implied risk allows — see the comments in the file for why `low` would fail `tf behavior validate`.

[`research-agent-delegate.behavior.yaml`](EXAMPLES/research-agent-delegate.behavior.yaml) is a worked delegation chain: it declares `delegation.delegated_from: research-agent.behavior.yaml` and narrows the parent's two allowed capabilities down to just `time.convert` with zero declared permissions — a genuine subset, checked by `behavior.check_delegation`.

[`time-convert-run.execution.yaml`](EXAMPLES/time-convert-run.execution.yaml) is a worked Execution Contract pinning down one specific `time.convert` call, with a cost/latency/trust ceiling and a JSON Schema its real output must satisfy.

[`time-relay.swarm.yaml`](EXAMPLES/time-relay.swarm.yaml) is a worked Swarm Contract: two independent `time.convert` agent sessions where the second agent's `source_timezone` argument comes directly from the first agent's real measured output, not a hardcoded value.

[`time-convert.eval.yaml`](EXAMPLES/time-convert.eval.yaml) is a worked `kind: capability` Eval Suite: three real correctness cases against `time.convert`, runnable with `--update-contract` to write the genuinely measured pass rate into its own `quality.benchmarks`. [`ask-routing.eval.yaml`](EXAMPLES/ask-routing.eval.yaml) is a worked `kind: ask` suite measuring `tf ask`'s real routing accuracy across labeled queries.

`tf passport show time.convert`, `tf repro freeze/replay`, and `tf compile time.convert --target langchain` all work directly against the `time.convert` example above with no separate fixture files of their own — a Reproducibility Manifest and a compiled tool stub are generated artifacts, not hand-authored contracts.

## What's Real vs. Not Yet

The Building Blocks list above marks individual items; this is the same accounting read as a flat list, moved here from README.md so that file can stay a 5-minute read. See [`SECURITY.md`](SECURITY.md) for the security-specific subset of this (data exfiltration/prompt-injection/jailbreak testing and findings).

**Real and tested:** schema validation, Capability Profile rendering, a computed (not just self-declared) Trust Score, a local file-based Registry (plus a real HTTP registry server/client pair — `registry_server.py`/`registry_remote.py` — the Planner can talk to instead), a Planner that ranks candidates by trust/cost/declared permissions/Behavior Contract allow-list against whichever `RegistryBackend` it's given and produces an inspectable Execution Trace, a Runtime that genuinely speaks the MCP protocol over stdio (and, via a second adapter, the real A2A protocol) to execute a wrapped capability, real Ed25519 signing/verification, a real execution-history log that replaces the Trust Score's old neutral placeholder with an actual measured success rate once a capability has been run, a secure-by-default permission gate, a Behavior Contract layer (`behavior.py`, `tf behavior validate/inspect/run`) enforcing allowed-capabilities/call-budget/timeout/permissions/risk-parity/HITL-approval/sandbox-requirement/multi-hop-delegation, an Execution Contract layer (`execution_contract.py`, `tf execution validate/inspect/run`) enforcing per-call cost/trust/latency budgets and output validation, a Swarm Contract layer (`swarm.py`, `tf swarm validate/inspect/run`) coordinating multiple independently-governed agent sessions into a real pipeline with genuine output-to-input handoff, real dependency-graph enforcement (`capability_graph.py`, `tf graph show`) that rejects a candidate whose declared dependencies don't resolve in the registry, real semantic search (`semantic_search.py`, `tf search --semantic`) using genuine local embeddings, natural-language capability routing (`llm_planner.py`, `tf ask`) via a real live LLM call whose output is verified against the registry and the target capability's own input schema before anything executes, signed Tool Receipts (`verification.py`, `tf run --sign-receipt`/`tf receipts chain|verify`) chaining a lightweight attestation per call rather than a full ZK proof, a generated, signable, and diffable AI-BOM (`bom.py`, `tf bom show`/`tf bom diff`), real evaluation engineering (`eval.py`, `tf eval validate/run`) that measures genuine capability correctness and `tf ask` routing accuracy and can write the result back into `quality.benchmarks` — verified to actually move the computed Trust Score, not just sit next to it — and resource-limit sandboxing (`sandbox.py`, `wraps.resource_limits`) verified against real CI across Linux/macOS/Windows — CPU-time and memory limits are both enforced on all three, macOS memory via a real RSS-polling watchdog rather than relying on `ulimit -v` alone (a real XNU kernel characteristic found via CI, fixed with a different mechanism rather than left as a documented gap — see SECURITY.md). Nothing in `EXAMPLES/` is custom-built — all five Capability Contracts wrap independently published MCP servers, and the automated test suite only exercises the four that need no credentials, with zero mocked MCP calls.

**Known, deliberate gaps (not implemented, not faked):**
- **Behavior Contract's remaining declarative-only fields** — `mission.*`, `risk.logging_required`, `ethics.*`, `governance.memory_policy`, `governance.data_residency` are schema-validated but not checked against any real subsystem (`risk.require_sandbox` moved to enforced once `sandbox.py` existed) — see `behavior.py`'s module docstring / SECURITY.md for exactly why each remaining one isn't.
- **Network/filesystem sandboxing** — `sandbox.py`'s resource limits bound memory/CPU only; no seccomp, network namespace, or filesystem jail exists around a process once it's been permitted to run.
- **Behavior Contract session persistence** — a `BehaviorSession`'s call-count/timeout budget lives only for that one Python object's lifetime; `tf behavior run` wires up exactly one call per CLI invocation.
- **Execution Contract session/history persistence** — each `tf execution run` is a one-shot resolve-validate-execute-check cycle; there's no persisted record of *which* Execution Contracts have been run beyond the shared execution-history log every capability call feeds into (`history.py`) regardless of which layer triggered it.
- **Swarm Contract's autonomous coordination / aggregate budget** — a Swarm Contract executes a *fixed, declared* pipeline; no agent decides its own next step, negotiates with another agent, or reacts to another agent's output beyond the literal `{{step.field}}` value handoff written into the file. Each agent's `BehaviorSession` budget (`max_tool_calls`/`timeout_seconds`) is independent — there's no shared, swarm-wide budget across all agents combined. Autonomous multi-agent decision-making would need a reasoning engine (an LLM) driving the Planner, a separate and much larger effort.
- **Execution Engine's elaborate scheduling** — DAG orchestration, parallel task graphs, checkpointing, retry policies as described in the whitepaper are not implemented. What's real: direct execution via a `ProtocolAdapter`, plus `execute_batch` for repeated calls to one contract.
- **Intelligence Fabric's full federation model** — a single Planner still talks to exactly one registry backend (local or remote) at a time; there's no combining several registries, no "no registry is authoritative" resolution across them yet. What's real: the network boundary and the `RegistryBackend` swap itself (`registry_server.py`/`registry_remote.py`) — see the diagram above.
- **Intelligence Exchange, Enterprise Governance, Billing** — no code exists for any of these; Phase 3/4 in `ROADMAP.md`.
- **Per-call process spawn for single `tf run` calls** — still one fresh subprocess per invocation (the right default for isolation between unrelated calls); only `tf benchmark`'s repeated calls to the *same* contract reuse a connection.
- **Remote/HTTP MCP servers** — only local `mcp` stdio servers are supported; `a2a` contracts connect to an already-running agent via `wraps.url` instead, since A2A is inherently a persistent-service protocol, not a per-call-spawned one.
- **No `EXAMPLES/` entry for `a2a`** — deliberately, since there's no generic public A2A agent yet for users to actually point it at.
- **`github-search-code.capability.yaml`'s authenticated call has not been run** — launching the real server, the MCP handshake, and input validation all run live (`pytest -m network`); only the final GitHub API call needs a `GITHUB_PERSONAL_ACCESS_TOKEN` this environment doesn't have.

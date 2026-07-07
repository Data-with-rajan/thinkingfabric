# ThinkingFabric — Roadmap

*This is the living, actively-updated companion to [`WHITEPAPER.md §15`](WHITEPAPER.md#15-roadmap) — update this file as phases progress; the whitepaper stays stable.*

## Phase 1 — Foundation

- [x] Asset format — Capability Contract as the first supported asset shape
- [x] Capability Contract schema — [`SPEC/capability.schema.json`](SPEC/capability.schema.json) (v0.1, `wraps`/`trust`/`economics`/`quality` sections; expect breaking changes)
- [x] CLI — `tf validate/inspect/publish/list/search/plan/run/benchmark`, see README Quickstart
- [x] Local runtime — real MCP stdio execution via the official `mcp` SDK (`src/thinkingfabric/runtime.py`)
- [x] Planner — trust/cost ranking + Execution Trace (`src/thinkingfabric/planner.py`)
- [x] Registry — local file-based (`src/thinkingfabric/registry.py`)
- [x] Signing — real Ed25519 (`tf keygen`/`tf sign`/`tf verify`, `src/thinkingfabric/signing.py`), wired into the computed Trust Score
- [x] Runtime-history-based trust — real execution log (`src/thinkingfabric/history.py`) replacing the old neutral placeholder
- [x] A2A protocol adapter — real, using the official `a2a-sdk` (`src/thinkingfabric/runtime.py::A2aAdapter`), tested against a real agent (`tests/fixtures/reverse_text_agent.py`) since no generic reference A2A agent exists to point at
- [x] Connection reuse for repeated calls — `tf benchmark` reuses one connection across its N runs instead of spawning fresh each time (`runtime.execute_batch`)
- [x] Behavior Contract — real enforcement of allowed-capabilities/call-budget/timeout/permissions/risk-parity/HITL-approval on top of the Planner and Runtime (`src/thinkingfabric/behavior.py`, `tf behavior validate/inspect/run`); concept credited to [UTCD](https://github.com/Data-with-rajan/UTCD)'s "Agent Behavior Contract" layer
- [x] Execution Contract — the third contract type: pins down one specific run's exact capability/arguments/cost/latency/trust budget and validates the real output against a declared JSON Schema (`src/thinkingfabric/execution_contract.py`, `tf execution validate/inspect/run`)
- [x] Broaden the local example set beyond one wrapped server per protocol — added `git-status`/`git-log` (real `mcp-server-git`, zero credentials, needs no fixed launch config at all)
- [x] Capability Graph, first real slice — `capability_graph.py` walks the `dependencies` field that has existed in `capability.schema.json` since Phase 1 with nothing ever checking it; the Planner now rejects a candidate whose declared dependencies don't resolve in the registry (same enforcement tier as cost/trust/permissions), `tf graph show` renders the real dependency tree, and cycle detection is real (DFS). Graph-based discovery (vs. today's string-prefix/embedding-based matching) remains conceptual.
- [x] `specializes`/`composes` relationships — real and walkable now (`build_specializes_graph()`/`build_composes_graph()`/`list_specializations()`), rendered in their own sections of `tf graph show`, deliberately NOT a Planner rejection reason the way `dependencies` is (descriptive/taxonomic, not a runtime need — see `capability_graph.py`'s module docstring). Not added to the shipped `EXAMPLES/` contracts, since none of the five real, independently-maintained MCP servers they wrap genuinely specialize or compose one another — tested instead with synthetic contracts, same pattern as the rest of `tests/test_capability_graph.py`.
- [x] Real semantic search — `semantic_search.py` + `tf search --semantic` rank capabilities by genuine embedding-based similarity (`fastembed`, ONNX Runtime, no PyTorch, no API key) between a natural-language query and a capability's `purpose` text, an optional extra (`pip install thinkingfabric[semantic]`) so the base install stays as lightweight as ever. Verified to actually discriminate semantically, not just on shared words. Not built: a precomputed/cached embedding index (today re-embeds every candidate per call — fine at current scale) and an LLM-API-based `EmbeddingProvider` (the extension point is real; no implementation was shipped untested against an API this environment has no credentials for).
- [x] Natural-language capability routing — `src/thinkingfabric/llm_planner.py` + `tf ask "<free text>"`: a real LLM call (via OpenRouter, free-tier model by default, no new dependency — `urllib` same as `registry_remote.py`) translates a request into a `capability_id` + `arguments`, both verified against the actual registry and the target capability's own `inputs` schema before `planner.plan()` is ever called, so a hallucinated capability or bad argument is rejected rather than executed. A genuine, honestly-scoped prompt-injection surface exists (a malicious contract's `purpose` field is fed into the router's prompt) — documented, not hidden, in SECURITY.md. Not built: multi-turn clarification, a second `LlmProvider` implementation (the Protocol exists for one).
- [x] Swarm Contract — the fourth contract type: `wraps.resource_limits`'s sibling for multi-agent coordination — `src/thinkingfabric/swarm.py` + `SPEC/swarm.schema.json` coordinate multiple named `BehaviorSession`s into a fixed, declared pipeline, with `{{step_name.field.path}}` placeholders threading one step's real execution output into a later step's real input arguments (`tf swarm validate/inspect/run`, `EXAMPLES/time-relay.swarm.yaml`). Fixed pipeline sequencing, not autonomous multi-agent negotiation/decision-making — that would need a reasoning engine (an LLM) driving the Planner, a separate effort.
- [x] Resource-limit sandboxing — `wraps.resource_limits` + `src/thinkingfabric/sandbox.py`: memory/CPU-time caps on a Capability Contract's spawned process, verified against real CI across Linux/macOS/Windows. CPU-time and memory limits are both enforced on all three: POSIX `ulimit` on Linux, Windows Job Objects, and — since a real gap was found via CI where macOS's XNU kernel doesn't reliably tie process termination to `ulimit -v`'s address-space limit — a real RSS-polling watchdog (`sandbox.watch_memory_macos`) on macOS that kills the process directly instead. Full OS-level sandboxing (network/filesystem containment via seccomp/network-namespaces) is Linux-only tooling with no Windows/macOS equivalent and remains a documented gap, not built here.
- [x] macOS memory watchdog — the fix for the gap the line above used to describe as accepted: `sandbox.watch_memory_macos()` is pure `psutil` polling logic with no platform-specific syscalls, so it's genuinely tested on every CI platform (not just macOS), even though it's only ever called from `runtime.py` on `darwin` specifically.
- [x] Prompt-injection hardening for `tf ask` — `llm_planner.py`'s system prompt now explicitly frames the capability catalog as untrusted data to read, never instructions to follow. Verified against the real OpenRouter API with an adversarial `purpose` field attempting to hijack routing (`tests/test_llm_planner.py`'s adversarial test) — measurably reduces, does not eliminate, the risk; the hallucination-guard checks remain what actually prevents a hijacked decision from executing.
- [x] `tf bom diff` — `bom.py`'s `diff_bom()` + CLI: compares a previously-generated/signed BOM against a freshly-regenerated one, catching real metadata drift (`wraps`/`dependencies`/`license`/`model_dependency`/`training_data_ref`) since the BOM was created — the concrete difference between a BOM being inert documentation and something actually checked against current state. Does not catch a wrapped server behaving differently from what it declares at runtime — that would need real network/process monitoring, a materially bigger feature.
- [x] Signed Behavior Contract delegation — `tf behavior sign`/`tf behavior verify` (same Ed25519 mechanism as Capability Contracts) + `behavior.check_signature()`: a signed contract loaded as a delegation parent whose signature no longer matches its content is rejected, catching post-signing tampering — the real fix for the gap SECURITY.md previously flagged (nothing stopped editing a delegation parent's file once it existed). `EXAMPLES/research-agent.behavior.yaml` ships genuinely signed. Signing remains opt-in and doesn't prove the signing key was authorized to grant the specific delegation — a trust-anchor problem out of scope here, same as Capability Contract signing.
- [x] Natural-language capability routing — `src/thinkingfabric/llm_planner.py` + `tf ask "<free text>"`: a real LLM call (via OpenRouter, free-tier model by default, no new dependency — `urllib` same as `registry_remote.py`) translates a request into a `capability_id` + `arguments`, both verified against the actual registry and the target capability's own `inputs` schema before `planner.plan()` is ever called, so a hallucinated capability or bad argument is rejected rather than executed. A genuine, honestly-scoped prompt-injection surface exists (a malicious contract's `purpose` field is fed into the router's prompt) — documented, not hidden, in SECURITY.md. Not built: multi-turn clarification, a second `LlmProvider` implementation (the Protocol exists for one).
- [x] Tool Receipts — `src/thinkingfabric/verification.py` + `tf run --sign-receipt`/`tf receipts chain|verify`: a real, signed (Ed25519, reusing `signing.py`), chained-per-capability attestation of a call's real inputs/output/latency — a practical alternative to full ZK-verified inference (10,000-100,000x proving overhead). `VerificationBackend` is a Protocol so a stronger mechanism (TEE attestation) could be added later.
- [x] AI-BOM — `src/thinkingfabric/bom.py` + `tf bom show <capability_id>`: a real, generated, signable CycloneDX-shaped Bill of Materials built from existing contract fields plus two new optional ones (`model_dependency`, `training_data_ref`) — a real answer to a gap the G7 Cybersecurity Working Group and a recent Agent-BOM security survey both flagged as having no tooling prototype yet.
- [x] Multi-hop delegation in Behavior Contract — `behavior.check_delegation` + schema's `delegation.delegated_from`: a delegate's resolved `tools.allowed_capabilities` and declared `execution.allowed_permissions` must each be a genuine subset of its delegator's, enforced transitively across multi-hop chains (`EXAMPLES/research-agent-delegate.behavior.yaml`). Not signed — the delegation reference is a plain file path, same pattern as Swarm Contract's `agents.*.behavior_contract`, not a cryptographically signed grant (see SECURITY.md).
- [x] Eval Suite — `src/thinkingfabric/eval.py` + [`SPEC/eval.schema.json`](SPEC/eval.schema.json) + `tf eval validate/run`: real evaluation engineering rather than self-declared `quality.benchmarks` numbers. `kind: capability` executes labeled test cases for real against a target capability and checks the actual output against `expect_output_schema`; `kind: ask` routes labeled queries through `tf ask`'s real LLM router and checks what it chose. `--update-contract` (kind: capability only) writes the genuinely measured pass rate into `quality.benchmarks` — verified to actually move the computed Trust Score (54 → 67 in a real before/after test), not just sit next to it. `EXAMPLES/time-convert.eval.yaml` and `EXAMPLES/ask-routing.eval.yaml` are worked examples for each kind. Not built: an eval-suite publishing/registry flow, and `kind: semantic_search` (ranking-quality evals for `tf search --semantic`).
- [x] Capability Passport — `src/thinkingfabric/passport.py` + `tf passport show <capability_id>`: aggregates trust/evaluations/permissions/SBOM/Capability Graph position/Tool Receipts into one report. Computes nothing new — a pure aggregation layer, same discipline `profile.py` already established.
- [x] Reproducibility Manifest — `src/thinkingfabric/reproducibility.py` + [`SPEC/reproducibility.schema.json`](SPEC/reproducibility.schema.json) + `tf repro freeze/replay/validate/inspect`: freezes a real capability call (contract content hash, exact arguments, output hash, and — if routed via `tf ask` — the exact model identifier/query) into a signed manifest, then re-executes against it later to catch contract drift and output drift independently. Verified with real freeze/replay round trips, including a genuine tampered-arguments case where the output mismatch is caught. Not built: re-verifying that an LLM router would still choose the same capability/arguments at replay time — the manifest records what was chosen, not a guarantee of routing stability.
- [x] Capability Compiler, first real slice — `src/thinkingfabric/compiler.py` + `tf compile <capability_id> --target langchain`: generates a working LangChain `@tool` stub from a Capability Contract, calling back into `runtime.execute()` rather than reimplementing protocol handling. Verified with a real import-and-invocation test (`pytest -m compiler`) proving the generated code actually calls the real wrapped MCP server. Deliberately scoped down from "LLVM for AI capabilities" — one direction, one framework, one capability at a time; other targets (CrewAI/Google ADK/AutoGen), the reverse direction, and multi-tool graph translation are not built.
- [ ] Publishing real contracts to an actual public registry location (five now exist locally in `EXAMPLES/`, but none are published anywhere outside this repo yet)
- [ ] Long-lived Behavior Contract sessions — today a `BehaviorSession`'s call-count/timeout budget only lives for one Python process/CLI invocation (`tf behavior run` wires up exactly one call); a persisted or server-hosted session that enforces the same budget across multiple separate invocations is not built yet

**Go-to-market:** contribute Capability Contracts for the 20 most-installed public MCP servers first, rather than waiting for organic adoption — see [`EXAMPLES/github-search-code.capability.yaml`](EXAMPLES/github-search-code.capability.yaml). This is the next concrete step — the reference implementation is ready to receive them.

**Kill criteria:** if, after ~6 months of doing this, no real MCP server author has adopted the contract format, or developers report it adds overhead without adding trust/discoverability — pivot. See [`WHITEPAPER.md §18`](WHITEPAPER.md#18-kill-criteria--when-to-stop).

## Phase 2 — Ecosystem

- [x] Intelligence Fabric, first slice — a real HTTP registry server (`registry_server.py`) + client `RegistryBackend` (`registry_remote.py`), with `planner.plan()` proven to work against either one (`registry_backend` parameter). `tf registry-server start` + `tf plan/run/publish/search --registry-url` are real, runnable commands. Not yet built: combining multiple registries into one federated view — a Planner still talks to exactly one backend at a time.
- Capability graph
- Trust
- Intelligence Exchange (renamed from "Marketplace" — publish/benchmark/certify/share, not just buy/sell)
- SDKs

## Phase 3 — Enterprise

- Enterprise governance
- Federation
- Certification
- Billing

## Phase 4 — Standard

- Independent foundation
- Multiple implementations
- Global ecosystem

---

## Success Metrics

| Milestone | Developers | Assets Published | Executions |
|---|---|---|---|
| Year 1 | 500 | 5,000 | 100K |
| Year 3 | 50K | 500K | 500M |
| Year 5 | 1M | 5M | 50B |

**Technical:** conformant implementations, runtime compatibility, planner accuracy, execution reliability.

**Ecosystem:** developers, published assets, active registries, marketplace activity.

**Business:** cloud customers, enterprise deployments, marketplace transactions, community growth.

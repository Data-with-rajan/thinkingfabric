# ThinkingFabric — Developer Guide

*Split out of README.md: this is the module-by-module map of the actual code, for anyone extending or reading the reference implementation. For "why does this exist" see [`WHITEPAPER.md`](WHITEPAPER.md); for "what's built vs conceptual" see [`ARCHITECTURE.md`](ARCHITECTURE.md); for "how do I run the tests / submit a change" see [`CONTRIBUTING.md`](CONTRIBUTING.md).*

## Repository layout

```
thinkingfabric/
├── README.md
├── LICENSE                         # Apache-2.0, matching pyproject.toml
├── WHITEPAPER.md
├── VISION.md
├── ROADMAP.md
├── ARCHITECTURE.md
├── SECURITY.md
├── DEVELOPER_GUIDE.md              # this file
├── CONTRIBUTING.md
├── pyproject.toml
├── .github/workflows/ci.yml        # lint + security scan + os/python test matrix + build verification
├── SPEC/
│   ├── capability.schema.json
│   ├── behavior.schema.json
│   ├── execution.schema.json
│   ├── swarm.schema.json
│   ├── eval.schema.json
│   └── reproducibility.schema.json
├── EXAMPLES/
│   ├── github-search-code.capability.yaml
│   ├── time-convert.capability.yaml
│   ├── web-fetch.capability.yaml
│   ├── git-status.capability.yaml
│   ├── git-log.capability.yaml
│   ├── research-agent.behavior.yaml
│   ├── research-agent-delegate.behavior.yaml
│   ├── time-convert-run.execution.yaml
│   ├── time-relay.swarm.yaml
│   ├── time-convert.eval.yaml
│   └── ask-routing.eval.yaml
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
│   ├── execution_contract.py      # Execution Contract: schema/resolution/constraints + output-schema validation
│   ├── swarm.py                   # Swarm Contract: multi-BehaviorSession pipeline + {{step.field}} output-to-input handoff
│   ├── capability_graph.py        # real dependency resolution + cycle detection over the `dependencies` field
│   ├── semantic_search.py         # real embedding-based (fastembed) similarity search — optional 'semantic' extra
│   ├── registry_server.py         # Intelligence Fabric first slice: real HTTP registry server (stdlib http.server)
│   ├── registry_remote.py         # RemoteRegistry — the RegistryBackend client half (stdlib urllib)
│   ├── sandbox.py                 # wraps.resource_limits: real memory/CPU-time caps (POSIX ulimit / Windows Job Objects)
│   ├── llm_planner.py             # NL-to-plan routing: real OpenRouter LLM call, verified against registry + inputs schema before executing
│   ├── verification.py            # Tool Receipts: signed, chained per-call attestations (VerificationBackend Protocol)
│   ├── bom.py                     # AI-BOM: generated, signable CycloneDX-shaped Bill of Materials for a Capability Contract
│   ├── eval.py                    # Eval Suite: real evaluation engineering — measured capability correctness + tf ask routing accuracy
│   ├── passport.py                # Capability Passport: aggregates trust/bom/graph/receipts/history into one report — no new computation
│   ├── reproducibility.py         # Reproducibility Manifest: freeze a real call, replay it later, detect contract/output drift
│   ├── compiler.py                # Capability Compiler: generates a working LangChain tool stub from a Capability Contract
│   ├── cli.py                     # the `tf` command (validate/inspect/publish/list/search/plan/run/ask/benchmark/keygen/sign/verify/behavior/execution/swarm/graph/registry-server/receipts/bom/eval/passport/repro/compile)
│   ├── _yaml.py                   # fast + verified-safe YAML loading
│   └── schemas/{capability,behavior,execution,swarm,eval,reproducibility}.schema.json   # bundled copies of SPEC/, kept in sync (tested)
├── tests/                         # pytest, zero mocked MCP/A2A calls
│   ├── test_security.py           # env allowlist, timeout+cleanup, no shell, no unsafe YAML, ReDoS
│   ├── test_signing.py            # real sign/verify/tamper-detection round trips
│   ├── test_history.py            # execution log recording + success-rate computation
│   ├── test_behavior.py           # Behavior Contract schema/risk-parity/BehaviorSession enforcement
│   ├── test_execution_contract.py # Execution Contract schema/resolution/constraints/output-validation
│   ├── test_git_examples.py       # git-status/git-log real execution against this repo's own .git
│   ├── test_registry_remote.py    # real HTTP registry server/client round trips + a federated plan-then-run
│   ├── test_sandbox.py            # real memory/CPU-time enforcement (kills an over-budget process for real)
│   ├── test_swarm.py              # real two-agent pipeline with genuine output-to-input value handoff
│   ├── test_capability_graph.py   # real dependency resolution/cycle detection + Planner rejection enforcement
│   ├── test_semantic_search.py    # cosine-similarity/ranking unit tests + real embedding tests (marker: semantic)
│   ├── test_a2a.py                # real A2A adapter tests (marker: a2a)
│   ├── test_passport.py           # Capability Passport aggregation over real trust/bom/graph/receipts/history
│   ├── test_reproducibility.py    # real freeze/replay round trips against time.convert, contract/output drift detection
│   ├── test_compiler.py           # generated LangChain stub syntax + a real import-and-invocation test (marker: compiler)
│   └── fixtures/reverse_text_agent.py   # minimal real A2A agent (official a2a-sdk), test-only
```

`RFC/`, `SDK/` (other languages), and a hosted `EXCHANGE/` will be added as each subsystem's work actually starts (per `ROADMAP.md`) — no point scaffolding empty folders before there's anything to put in them.

## Structure (SOLID, not just claimed)

- **`runtime.py`** — a `ProtocolAdapter` ABC with two implementations: `McpStdioAdapter` (local stdio, with connection-reuse via `execute_batch()`) and `A2aAdapter` (real A2A over HTTP, via `wraps.url`). Adding a third protocol means writing a new adapter and registering it in `_ADAPTERS`, not editing existing branching (Open/Closed) — this is exactly what happened going from one adapter to two.
- **`registry.py`** / **`registry_remote.py`** — a `RegistryBackend` Protocol with two real implementations now: `LocalFileRegistry` and `RemoteRegistry` (talks to `registry_server.py` over HTTP). `planner.plan()`'s `registry_backend` parameter is what proves the Dependency Inversion claim isn't just a docstring: it accepts either one, defaulting to `LocalFileRegistry` for backward compatibility with every existing caller.
- **`signing.py`** / **`history.py`** — each a separate, focused module (real Ed25519 signing; a real execution-outcome log) rather than folded into `trust.py`, which only consumes their results.
- **`behavior.py`** — the Behavior Contract's own schema/validation/enforcement, kept separate from `planner.py`/`runtime.py`; it *consumes* the Planner's `allowed_capability_ids`/`allowed_permissions` gates rather than duplicating them, so the two layers stay independently testable.

## The contract stack, in code

Four distinct contract types exist, each with its own schema and loader, deliberately not merged into one mega-schema:

| Contract | Answers | Schema | Module |
|---|---|---|---|
| Capability Contract | What can this tool do? | `SPEC/capability.schema.json` | `schema.py`, `contract.py` |
| Behavior Contract | How may an agent use these tools across a session? | `SPEC/behavior.schema.json` | `behavior.py` |
| Execution Contract | How should *this one run* go, and did it? | `SPEC/execution.schema.json` | `execution_contract.py` |
| Swarm Contract | How do multiple agent sessions hand real data to each other? | `SPEC/swarm.schema.json` | `swarm.py` |

None of the four care whether the Registry they're resolving capabilities against is `LocalFileRegistry` or `RemoteRegistry` — both satisfy the same `RegistryBackend` Protocol, and `planner.plan()`'s `registry_backend` parameter is where that swap actually happens.

Swarm Contract is orthogonal to the other three rather than another rung below them: `SwarmSession` constructs one `BehaviorSession` per declared agent and runs a fixed, declared pipeline of steps across them, resolving `{{step_name.field.path}}` placeholders in later steps' arguments against earlier steps' real `ExecutionResult.output`. Each agent's own Behavior Contract enforcement (budget, permissions, risk parity, HITL) is untouched underneath — Swarm Contract adds sequencing and data flow, it doesn't bypass anything.

A Behavior Contract can also declare `delegation.delegated_from`, a relative path to another Behavior Contract file it's a delegate of — the same path-resolution pattern Swarm Contract already uses for `agents.*.behavior_contract`. `behavior.check_delegation` enforces it's a genuine narrowing (resolved capabilities and declared permissions each a subset of the parent's, never wider), and multi-hop chains fall out for free: validating a contract recursively validates the parent it delegates from. Behavior Contracts can be signed too (`tf behavior sign`/`verify`, same Ed25519 mechanism `signing.py` already provides) — `behavior.check_signature` gives this real teeth for delegation specifically: any signed contract loaded as a delegation parent whose signature no longer matches its content is rejected, so editing a parent post-signing (without the private key) breaks any delegate that points at it. Signing stays opt-in; an unsigned parent behaves exactly as before.

The Planner and Runtime are what the other three ultimately reach: a Capability Contract tells them what's possible, a Behavior Contract (via `BehaviorSession`) restricts what's allowed for a given agent across many calls, and an Execution Contract (`run_execution_contract()`) pins down and then checks the specific parameters and outcome of exactly one call — resolved by an exact `registry.get()` lookup rather than the Planner's ranked search, since it names one concrete capability rather than asking the system to choose among candidates. Swarm Contract reaches them only indirectly, one `BehaviorSession` at a time per pipeline step, as described above.

## CLI command reference

`tf <command>` — full help via `tf --help` / `tf <command> --help`:

- `validate` / `inspect` — Capability Contract schema check / Capability Profile rendering
- `keygen` / `sign` / `verify` — Ed25519 keypair + signing + verification
- `publish` / `list` / `search` — Registry operations
- `plan` / `run` / `benchmark` — Planner ranking / real execution / repeated-call latency measurement
- `behavior validate` / `behavior inspect` / `behavior run` — Behavior Contract operations (see WHITEPAPER.md's "Behavior Contract" section)
- `behavior sign` / `behavior verify` — Ed25519 signing for a Behavior Contract (same mechanism as `tf sign`/`tf verify`); a signed contract used as a delegation parent gets real tamper detection — see the "delegation" entry below
- `execution validate` / `execution inspect` / `execution run` — Execution Contract operations (see WHITEPAPER.md's "Execution Contract" section)
- `swarm validate` / `swarm inspect` / `swarm run` — Swarm Contract operations: a fixed multi-agent pipeline with real output-to-input handoff (see WHITEPAPER.md's "Swarm Contract" section)
- `registry-server start` — run a real HTTP registry server (`--registry-dir`/`--host`/`--port`); `publish`/`search`/`plan`/`run` all accept `--registry-url` instead of `--registry-dir` to talk to one
- `graph show <capability_id>` — render the real relationship graph: `dependencies` (missing entries and cycles both flagged; the Planner rejects any candidate whose declared `dependencies` don't resolve in the registry), plus `composes` and `specializes` (also real and walkable, but descriptive/taxonomic — not a Planner rejection reason, see `capability_graph.py`'s module docstring) and a reverse "specialized by" lookup
- `search --semantic "<natural language query>"` — real embedding-based similarity ranking instead of dot-hierarchy prefix matching; needs the `semantic` extra (`pip install thinkingfabric[semantic]`)
- `ask "<natural language query>"` — real LLM call (OpenRouter) translates free text into a `capability_id` + `arguments`, verified against the registry and that capability's own `inputs` schema before it's ever handed to `planner.plan()`; needs `OPENROUTER_API_KEY` in the environment, no extra dependency (`--model` to override the free-tier default, `--dry-run` to see the translation without executing)
- `run ... --sign-receipt <key.pem>` — after executing, record a signed Tool Receipt attesting this call's inputs/output/latency, chained to any earlier receipts for this capability@version
- `receipts chain <capability_id>` / `receipts verify <capability_id>` — list a capability's real receipt chain, or verify every signature and link in it is intact (tampering breaks verification, not just a warning)
- `bom show <capability_id>` — render a generated, CycloneDX-shaped AI-BOM built from the contract's `wraps`/`dependencies`/`license`/`model_dependency`/`training_data_ref` fields (`--sign` to sign it, reusing `tf sign`'s same Ed25519 mechanism; `--out` to write to a file)
- `bom diff <bom-file> <capability_id>` — compare a previously-generated/signed BOM against a freshly-regenerated one, catching real drift since it was created (exits 1 if anything changed, so it's usable as a CI-style check)
- `eval validate <eval-suite.yaml>` — schema check for an Eval Suite (`kind: capability` or `kind: ask`)
- `eval run <eval-suite.yaml>` — run it for real: `kind: capability` executes each case against the target capability and checks the output; `kind: ask` routes each case's query through `tf ask`'s real LLM router and checks what it chose. Exits 1 if any case fails. `--update-contract <capability.yaml>` (kind: capability only) writes the genuinely measured pass rate into that contract's own `quality.benchmarks`
- `passport show <capability_id>` — one aggregated report: computed Trust Score, real evaluations, permissions, SBOM, Capability Graph position (dependencies/specializes/composes), and the Tool Receipt chain — every value computed by an existing command, nothing new
- `repro freeze <capability_id> --arg k=v ... --out manifest.yaml` — execute a capability for real right now and sign a Reproducibility Manifest pinning its contract's content hash, the exact arguments, and the exact output hash (`--model`/`--query` if this call was originally routed via `tf ask`, so the exact model identifier is pinned too, not a floating alias)
- `repro replay <manifest.yaml>` — re-execute against a frozen manifest and report whether the contract has drifted since freezing and whether the output hash still matches; exits 1 if not reproducible
- `repro validate` / `repro inspect` — schema check / render a Reproducibility Manifest
- `compile <capability_id> --target langchain` — generate a working LangChain `@tool` stub wrapping the published capability (calls back into `runtime.execute()`, not a reimplementation); `--out` to write to a file

## Full command walkthrough

Moved here from README.md so that file can stay a short overview. Assumes the Quickstart's `tf publish` steps have already run.

```bash
# real latency, measured, against the contract's declared figures
tf benchmark time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=UTC --runs 5

# sign and verify a contract (Ed25519) — see SECURITY.md#signing for what this does and doesn't prove
tf keygen --name mykey
tf sign EXAMPLES/time-convert.capability.yaml --key ~/.thinkingfabric/keys/mykey.pem --out /tmp/signed.yaml
tf verify /tmp/signed.yaml

# github.search.code needs explicit permission grants before the Planner will select it —
# see SECURITY.md#permission-enforcement for why
tf run github.search.code --arg q=test --allow-permission internet --allow-permission github

# a Behavior Contract restricts which capabilities/permissions/budget an agent gets
tf behavior validate EXAMPLES/research-agent.behavior.yaml --registry-dir ~/.thinkingfabric/registry
tf behavior run EXAMPLES/research-agent.behavior.yaml time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata

# an Execution Contract pins down one specific run's arguments/budget, then
# checks the real output against a declared JSON Schema
tf execution validate EXAMPLES/time-convert-run.execution.yaml --registry-dir ~/.thinkingfabric/registry
tf execution run EXAMPLES/time-convert-run.execution.yaml --registry-dir ~/.thinkingfabric/registry

# Intelligence Fabric first slice: run a real registry server (separate terminal,
# Ctrl+C to stop), then point publish/search/plan/run at it with --registry-url
# instead of --registry-dir — genuinely two processes talking over real HTTP
tf registry-server start --port 8420
tf publish EXAMPLES/time-convert.capability.yaml --registry-url http://127.0.0.1:8420
tf plan time.convert --registry-url http://127.0.0.1:8420 --min-trust 1
tf run time.convert --registry-url http://127.0.0.1:8420 --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=Asia/Kolkata

# a Swarm Contract runs two independent agent sessions in a fixed pipeline —
# agent_b's source_timezone below comes from agent_a's REAL measured output
# (target.timezone), not a value written in the file
tf publish EXAMPLES/github-search-code.capability.yaml --registry-dir ~/.thinkingfabric/registry   # research-agent.behavior.yaml needs both published
tf swarm validate EXAMPLES/time-relay.swarm.yaml --registry-dir ~/.thinkingfabric/registry
tf swarm run EXAMPLES/time-relay.swarm.yaml --registry-dir ~/.thinkingfabric/registry

# tf graph show renders dependencies, composes, and specializes; every
# EXAMPLES/ contract declares none of them, so this shows leaf nodes for all
# three sections — publish a contract with a real dependencies/composes/
# specializes entry to see the relationship (and any missing target) rendered
tf graph show time.convert --registry-dir ~/.thinkingfabric/registry

# real semantic search (needs: pip install thinkingfabric[semantic]) — ranks
# by genuine embedding similarity between your query and each capability's
# purpose text, not keyword matching
tf search "I need something to read source code from a repository" --semantic --registry-dir ~/.thinkingfabric/registry

# tf ask: a real LLM call (needs OPENROUTER_API_KEY) translates free text into
# a capability_id + arguments, verified against the registry and the target
# capability's own inputs schema before it's ever executed — a hallucinated
# capability or a bad argument is caught here, not run
export OPENROUTER_API_KEY=sk-or-...
tf ask "convert 9am UTC to Kolkata time" --registry-dir ~/.thinkingfabric/registry

# a delegate Behavior Contract narrows what its parent allows — this one only
# gets time.convert and zero permissions, a strict subset of
# research-agent.behavior.yaml's [time.convert, github.search.code]. The
# parent ships genuinely signed (tf behavior sign) so this also demonstrates
# real tamper detection: edit any field in research-agent.behavior.yaml and
# re-run this — it now fails with "signature failed verification"
tf behavior validate EXAMPLES/research-agent-delegate.behavior.yaml --registry-dir ~/.thinkingfabric/registry

# sign a Tool Receipt after a real execution, then verify the chain — tampering
# with a recorded receipt (edit the log file directly) breaks verification
tf run time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=UTC --sign-receipt ~/.thinkingfabric/keys/mykey.pem --registry-dir ~/.thinkingfabric/registry
tf receipts chain time.convert --registry-dir ~/.thinkingfabric/registry
tf receipts verify time.convert --registry-dir ~/.thinkingfabric/registry

# tf bom show renders a generated, CycloneDX-shaped AI-BOM from the contract's
# existing fields (wraps/dependencies/license) plus model_dependency/
# training_data_ref if declared; --sign reuses tf sign's same Ed25519 mechanism
tf bom show time.convert --registry-dir ~/.thinkingfabric/registry --sign ~/.thinkingfabric/keys/mykey.pem --out /tmp/time-convert.bom.json

# tf bom diff catches real drift: regenerates today's BOM and compares it
# against a previously-generated one — exits 1 if the contract changed since
tf bom diff /tmp/time-convert.bom.json time.convert --registry-dir ~/.thinkingfabric/registry

# tf eval: real evaluation engineering. kind: capability executes each case
# for real against time.convert and checks the output; --update-contract
# writes the genuinely measured pass rate into quality.benchmarks, a real
# 25%-weighted input to the computed Trust Score — copy the example first
# so this doesn't overwrite the shipped file, then `tf inspect` the copy
# before and after to see the computed score actually move
cp EXAMPLES/time-convert.capability.yaml /tmp/time-convert-copy.capability.yaml
tf eval validate EXAMPLES/time-convert.eval.yaml
tf eval run EXAMPLES/time-convert.eval.yaml --registry-dir ~/.thinkingfabric/registry --update-contract /tmp/time-convert-copy.capability.yaml

# kind: ask measures tf ask's real routing accuracy across labeled queries
# instead of a handful of manually-run examples (needs OPENROUTER_API_KEY)
tf eval run EXAMPLES/ask-routing.eval.yaml --registry-dir ~/.thinkingfabric/registry --model openai/gpt-oss-20b:free

# tf passport show aggregates trust/evaluations/permissions/SBOM/graph
# position/receipts into one report — everything below it is computed by
# a command you've already seen above, just gathered in one place
tf passport show time.convert --registry-dir ~/.thinkingfabric/registry

# tf repro freeze executes for real right now and signs a manifest pinning
# the exact capability@version, the contract's own content hash, the exact
# arguments, and the exact output hash. tf repro replay re-executes against
# it later and reports whether the contract has drifted and whether the
# output still matches — try editing time-convert.capability.yaml's
# `purpose` field after freezing and replaying again to see contract drift
# get flagged even though the wrapped tool's actual behavior hasn't changed
tf repro freeze time.convert --arg source_timezone=UTC --arg time=09:00 --arg target_timezone=UTC --registry-dir ~/.thinkingfabric/registry --out /tmp/manifest.yaml
tf repro replay /tmp/manifest.yaml --registry-dir ~/.thinkingfabric/registry

# tf compile generates a real, working LangChain tool stub from a published
# capability — the generated function calls back into runtime.execute(),
# it doesn't reimplement the MCP protocol handling (needs: pip install
# thinkingfabric[compiler], or just langchain-core, to actually import and
# call the generated stub — generating the code itself needs nothing extra)
tf compile time.convert --target langchain --registry-dir ~/.thinkingfabric/registry --out /tmp/time_convert_tool.py
```

## Development environment

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for installing the dev extras, running the test suite (including the marker-gated stress/security/network/a2a suites), linting, and the CI pipeline.

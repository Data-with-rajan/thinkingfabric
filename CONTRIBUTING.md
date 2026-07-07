# Contributing to ThinkingFabric

*Split out of README.md. See [`DEVELOPER_GUIDE.md`](DEVELOPER_GUIDE.md) for the module map, [`SECURITY.md`](SECURITY.md) for security-specific details.*

## Setup

```bash
pip install -e ".[dev]"
```

Installs the package in editable mode plus `pytest`, `psutil`, `ruff`, `bandit`, and the real MCP/A2A example servers/SDKs the test suite runs against.

## Running tests

```bash
pytest                  # fast default suite
pytest -m stress        # scale/concurrency/adversarial-input tests
pytest -m security      # security hardening regression tests (spawns real subprocesses, ~10-20s)
pytest -m network       # tests needing real outbound internet (mcp-server-fetch, github-mcp-server via npx)
pytest -m a2a           # real A2A adapter tests (needs a2a-sdk/uvicorn, starts a real local test agent)
pytest -m semantic      # real embedding-based search tests (needs the 'semantic' extra, downloads a small model on first run)
pytest -m llm           # real LLM-routing tests against OpenRouter (needs a real OPENROUTER_API_KEY env var, no extra dependency)
pytest -m compiler      # real import+invocation test of a `tf compile` generated tool stub (needs the 'compiler' extra)
```

The default `pytest` run excludes `network`/`stress`/`security`/`a2a`/`semantic`/`llm` (see `pyproject.toml`'s `addopts`) so a quick local run stays fast; all together are what CI actually runs. Zero mocked MCP/A2A calls anywhere in the suite — every test that touches a protocol adapter talks to a real server or a real minimal test agent (the `llm` tests are the one place a Protocol test double is used, and only to test `translate_query()`'s own validation logic against outputs a real model can't be made to reliably produce on demand — see `tests/test_llm_planner.py::_FakeProvider`'s docstring).

## Linting and static analysis

```bash
ruff check src/ tests/
bandit -r src/
```

Both must report zero issues before a PR is merged (one documented `# nosec` exception exists — see `_yaml.py`).

## Building and verifying the distributable

```bash
python -m build
```

CI additionally installs the actual built wheel (not `pip install -e .`) into a clean environment and runs `tf --help` / `tf validate` against it — the real distribution path, not just the dev path.

## Continuous Integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml):

- **`lint`** — `ruff check` + `bandit -r src/`, zero issues.
- **`test`** — the default + stress + security suites across a 9-way OS × Python matrix (ubuntu/windows/macos × 3.11/3.12/3.13).
- **`test-network`** — the real-server tests (`mcp-server-fetch`, `github-mcp-server` via `npx`), non-blocking since they depend on external services this repo doesn't control.
- **`test-a2a`** — the real A2A adapter tests against `tests/fixtures/reverse_text_agent.py`; non-blocking until proven stable across more runs (real subprocess startup timing varied 3–28s locally under heavy session load).
- **`test-semantic`** — the real embedding-based search tests (downloads a real ~65MB model from Hugging Face on first use); non-blocking until proven stable against CI's network conditions, same caution as `test-network`/`test-a2a`.
- **`test-llm`** — the real LLM-routing tests against OpenRouter, using an `OPENROUTER_API_KEY` repo secret; non-blocking, and skips cleanly (not a failure) if that secret isn't configured on a given fork/repo, same reasoning as the other optional-credential jobs.
- **`build`** — builds and installs the real wheel, smoke-tests the CLI against it.

After the first push, the full 9-way matrix passed on the first attempt — notable because every line of code had, until then, only ever run on one Windows machine. The one thing that did fail on that first run was a test asserting the literal wording of `https://example.com`'s page content, which had drifted slightly from what local testing saw; loosened to check structure instead of exact copy, verified, green on the second run.

## Adding a new Capability Contract example

1. Find a real, independently published MCP (or A2A) server — don't write one for this repo (`EXAMPLES/` only wraps things that already exist and are maintained elsewhere).
2. Write the `.capability.yaml` following `SPEC/capability.schema.json`; `tf validate` it against a real launch of the server, not just against the schema — input field names in particular are worth confirming live (an earlier draft of `github-search-code.capability.yaml` had the wrong field name until this step caught it).
3. Only declare `trust`/`quality` numbers you've actually measured — `tf benchmark` measures real latency; `tf eval run --update-contract` measures real correctness and writes a genuine `quality.benchmarks` score (see "Adding a new Eval Suite" below). An invented number is worse than an absent one.
4. Add it to the table in README.md and to whichever `conftest.py` fixtures make sense.

## Adding a new Behavior Contract example

Follow `EXAMPLES/research-agent.behavior.yaml`'s pattern: pick real, already-published Capability Contracts for `tools.allowed_capabilities`, and run `tf behavior validate` against a registry that actually has them published — risk-parity failures are only caught this way, not by reading the schema alone.

For a delegate contract (`delegation.delegated_from`), follow `EXAMPLES/research-agent-delegate.behavior.yaml`'s pattern instead: the referenced parent file must exist in the same directory (same path-resolution rule as Swarm Contract's `agents.*.behavior_contract`), and the delegate's `tools.allowed_capabilities`/`execution.allowed_permissions` must each be a genuine subset of the parent's — `tf behavior validate` catches a widening violation the same way it catches a risk-parity one.

## Adding a new Eval Suite

Follow `EXAMPLES/time-convert.eval.yaml` (`kind: capability`) or `EXAMPLES/ask-routing.eval.yaml` (`kind: ask`)'s pattern: `tf eval validate` first against the schema, then `tf eval run` against a real, populated registry before trusting any case — an `expect_output_schema`/`expect_capability_id` that looks right on paper can still be wrong about the real output shape (this repo's own `time-convert.eval.yaml` had a case checking for `"+0h"` before a real run showed the actual field is `"+0.0h"`). Only wire `--update-contract` into a workflow once you've confirmed the suite's cases genuinely pass or fail for the right reasons — a passing eval suite with a wrong assertion is worse than no eval suite at all.

## License

Apache-2.0 (see `LICENSE`), matching `pyproject.toml`.

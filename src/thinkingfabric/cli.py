"""The `tf` command line tool — see README.md Quickstart."""

from __future__ import annotations

import json
import os
import statistics
import sys
from pathlib import Path

import click
import yaml
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from thinkingfabric import behavior as behavior_lib
from thinkingfabric import capability_graph
from thinkingfabric import execution_contract as execution_contract_lib
from thinkingfabric import history, planner, registry, runtime, signing
from thinkingfabric import bom as bom_lib
from thinkingfabric import compiler as compiler_lib
from thinkingfabric import eval as eval_lib
from thinkingfabric import llm_planner
from thinkingfabric import passport as passport_lib
from thinkingfabric import reproducibility as reproducibility_lib
from thinkingfabric import semantic_search as semantic_search_lib
from thinkingfabric import swarm as swarm_lib
from thinkingfabric import verification
from thinkingfabric.contract import load_and_validate, load_contract_file
from thinkingfabric.profile import render as render_profile
from thinkingfabric.registry_remote import RemoteRegistry
from thinkingfabric.registry_server import RegistryServer
from thinkingfabric.schema import ContractValidationError


def _fix_windows_console_encoding() -> None:
    """Rich's box-drawing characters get mangled on Windows terminals still
    using a legacy (non-UTF-8) code page. Force UTF-8 on stdout/stderr rather
    than requiring users to set PYTHONUTF8=1 themselves."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                # Best-effort: a stream that exists but can't be reconfigured
                # (e.g. certain redirected/piped output) just keeps its
                # original encoding — narrowed from a blanket `except
                # Exception` so a genuinely unexpected error isn't hidden.
                pass


_fix_windows_console_encoding()

console = Console()
err_console = Console(stderr=True)

# Anything interpolated into a console.print f-string that did NOT come from
# a literal string we wrote (file paths, query text, jsonschema messages,
# MCP tool output, ...) must be passed through escape() first — Rich treats
# square brackets as markup, so e.g. a jsonschema regex message containing
# "[a-z0-9]" gets silently swallowed as a (nonexistent) style tag otherwise.
# Caught this for real while testing `tf validate` against a bad contract.


def _print_candidates(trace) -> None:
    """Shared by plan/run/benchmark: show why each candidate was or wasn't
    selectable — a bare "no candidate met constraints" (the previous `run`/
    `benchmark` behavior) doesn't tell you whether that was cost, trust, or
    a permission the capability isn't allowed to use."""
    for c in trace.candidates:
        flag = "[green]OK[/green]" if c.meets_constraints else f"[red]rejected[/red] ({escape(c.rejection_reason or '')})"
        console.print(f"  {escape(c.id)}@{escape(c.version)}  trust={c.computed_trust}  cost={c.cost_per_call_usd}  {flag}")


def _parse_kv_args(pairs: tuple[str, ...]) -> dict:
    args = {}
    for pair in pairs:
        if "=" not in pair:
            raise click.BadParameter(f"expected key=value, got '{pair}'")
        key, _, value = pair.partition("=")
        try:
            args[key] = json.loads(value)
        except json.JSONDecodeError:
            args[key] = value
    return args


@click.group()
@click.version_option(package_name="thinkingfabric")
def main() -> None:
    """ThinkingFabric — describe intelligence once, execute anywhere."""


@main.command()
@click.argument("path", type=click.Path(exists=True))
def validate(path: str) -> None:
    """Validate a Capability Contract file against the schema."""
    try:
        contract = load_and_validate(path)
    except ContractValidationError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)
    console.print(f"[green]VALID[/green] {escape(path)} ({escape(contract['id'])}@{escape(contract['version'])})")


@main.command()
@click.argument("path", type=click.Path(exists=True))
def inspect(path: str) -> None:
    """Render the Capability Profile ('nutrition label') for a contract file."""
    contract = load_and_validate(path)
    console.print(render_profile(contract))


@main.command()
@click.option("--name", default="default", show_default=True, help="Key name (file: <name>.pem).")
@click.option("--key-dir", type=click.Path(path_type=Path), default=signing.DEFAULT_KEY_DIR, show_default=True)
def keygen(name: str, key_dir: Path) -> None:
    """Generate a new Ed25519 keypair for signing contracts."""
    path = key_dir / f"{name}.pem"
    if path.exists():
        err_console.print(f"[red]refusing to overwrite existing key[/red] {escape(str(path))}")
        raise SystemExit(1)
    private_key, public_key = signing.generate_keypair()
    signing.save_private_key(private_key, path)
    console.print(f"[green]generated[/green] {escape(str(path))}")
    console.print("Keep the private key file secret — anyone with it can sign contracts as you.")
    console.print(f"Public key (safe to share): {signing.public_key_to_b64(public_key)}")


@main.command(name="sign")
@click.argument("path", type=click.Path(exists=True))
@click.option("--key", "key_path", type=click.Path(exists=True, path_type=Path), required=True, help="Private key .pem to sign with.")
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Output path (default: overwrite PATH).")
def sign_cmd(path: str, key_path: Path, out: Path | None) -> None:
    """Sign a Capability Contract with an Ed25519 private key."""
    contract = load_and_validate(path)
    private_key = signing.load_private_key(key_path)
    signed = signing.sign_contract(contract, private_key)
    dest = out or Path(path)
    dest.write_text(yaml.safe_dump(signed, sort_keys=False), encoding="utf-8")
    console.print(f"[green]signed[/green] {escape(str(dest))} with {escape(str(key_path))}")


@main.command(name="verify")
@click.argument("path", type=click.Path(exists=True))
def verify_cmd(path: str) -> None:
    """Verify a Capability Contract's embedded Ed25519 signature."""
    contract = load_contract_file(path)
    result = signing.verify_contract(contract)
    if result.valid:
        console.print(f"[green]VALID SIGNATURE[/green] {escape(path)}")
        console.print(f"  public key: {escape(result.public_key_b64 or '')}")
        console.print(f"  signed at:  {escape(result.signed_at or '')}")
    else:
        err_console.print(f"[red]INVALID[/red] {escape(path)}: {escape(result.reason)}")
        raise SystemExit(1)


@main.command()
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Publish to a remote tf registry-server instead of a local directory (e.g. http://host:port).")
def publish(path: str, registry_dir: Path, registry_url: str | None) -> None:
    """Validate and publish a contract into the registry (local by default, or a remote registry-server via --registry-url)."""
    if registry_url:
        key = RemoteRegistry(registry_url).publish(path)
        console.print(f"[green]published[/green] {escape(path)} -> {escape(registry_url)}/contracts ({escape(key)})")
    else:
        dest = registry.publish(path, registry_dir)
        console.print(f"[green]published[/green] {escape(path)} -> {escape(str(dest))}")


@main.command(name="list")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def list_cmd(registry_dir: Path) -> None:
    """List every contract published to the local registry."""
    contracts = registry.list_all(registry_dir)
    if not contracts:
        console.print(f"(empty registry: {escape(str(registry_dir))})")
        return
    table = Table()
    table.add_column("id")
    table.add_column("version")
    table.add_column("publisher")
    table.add_column("trust (declared)")
    for c in contracts:
        table.add_row(
            escape(c["id"]),
            escape(c["version"]),
            escape(c.get("publisher", "—")),
            str(c.get("trust", {}).get("score", "—")),
        )
    console.print(table)


@main.command()
@click.argument("query")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Search a remote tf registry-server instead of a local directory.")
@click.option(
    "--semantic",
    is_flag=True,
    help="Rank by real semantic similarity (embeddings) between QUERY and each capability's purpose, "
    "instead of dot-hierarchy prefix matching. Needs the 'semantic' extra: pip install thinkingfabric[semantic].",
)
@click.option("--top-k", type=int, default=5, show_default=True, help="Only with --semantic: how many results to show.")
def search(query: str, registry_dir: Path, registry_url: str | None, semantic: bool, top_k: int) -> None:
    """Search the registry by capability id (dot-hierarchy prefix match by default, or --semantic for real embedding-based similarity), local by default or remote via --registry-url."""
    if semantic:
        all_contracts = RemoteRegistry(registry_url).list_all() if registry_url else registry.list_all(registry_dir)
        try:
            results = semantic_search_lib.semantic_search(query, all_contracts, top_k=top_k)
        except ImportError as e:
            err_console.print(f"[red]{escape(str(e))}[/red]")
            raise SystemExit(1)
        if not results:
            location = registry_url or str(registry_dir)
            console.print(f"no capability found in {escape(location)} (registry is empty)")
            return
        for contract, score in results:
            console.print(f"[bold]similarity: {score:.3f}[/bold]")
            console.print(render_profile(contract))
        return

    matches = RemoteRegistry(registry_url).search(query) if registry_url else registry.search(query, registry_dir)
    if not matches:
        location = registry_url or str(registry_dir)
        console.print(f"no capability matching '{escape(query)}' in {escape(location)}")
        return
    for c in matches:
        console.print(render_profile(c))


@main.command()
@click.argument("query")
@click.option("--max-cost", type=float, default=None)
@click.option("--min-trust", type=float, default=None)
@click.option(
    "--allow-permission",
    "allowed_permissions",
    multiple=True,
    help="Permission a candidate is allowed to declare (repeatable). Omit entirely to only "
    "consider capabilities that declare no permissions at all — secure by default.",
)
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Plan against a remote tf registry-server instead of a local directory.")
@click.option("--json", "as_json", is_flag=True, help="Print the Execution Trace as JSON.")
def plan(
    query: str,
    max_cost: float | None,
    min_trust: float | None,
    allowed_permissions: tuple[str, ...],
    registry_dir: Path,
    registry_url: str | None,
    as_json: bool,
) -> None:
    """Rank registry candidates for QUERY and print the Execution Trace explaining the pick."""
    backend = RemoteRegistry(registry_url) if registry_url else None
    trace = planner.plan(
        query, registry_dir, max_cost=max_cost, min_trust=min_trust, allowed_permissions=frozenset(allowed_permissions), registry_backend=backend
    )
    if as_json:
        console.print_json(trace.to_json())
        return
    _print_candidates(trace)
    console.print()
    if trace.chosen:
        console.print(f"[bold green]{escape(trace.reason)}[/bold green]")
    else:
        console.print(f"[bold red]{escape(trace.reason)}[/bold red]")
        raise SystemExit(1)


@main.command()
@click.argument("query")
@click.option("--arg", "arg_pairs", multiple=True, help="key=value input argument (repeatable).")
@click.option("--max-cost", type=float, default=None)
@click.option("--min-trust", type=float, default=None)
@click.option(
    "--allow-permission",
    "allowed_permissions",
    multiple=True,
    help="Permission the chosen capability is allowed to declare (repeatable). Omit entirely to "
    "only run capabilities that declare no permissions at all — secure by default.",
)
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Plan/run against a remote tf registry-server instead of a local directory.")
@click.option(
    "--sign-receipt",
    "sign_receipt_key",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Private key .pem — after executing, record a signed Tool Receipt (see `tf receipts`) attesting this call's inputs/output/latency, chained to any earlier receipts for this capability@version.",
)
def run(
    query: str,
    arg_pairs: tuple[str, ...],
    max_cost: float | None,
    min_trust: float | None,
    allowed_permissions: tuple[str, ...],
    registry_dir: Path,
    registry_url: str | None,
    sign_receipt_key: Path | None,
) -> None:
    """Plan QUERY, then actually execute the chosen capability via its wrapped MCP server."""
    backend = RemoteRegistry(registry_url) if registry_url else None
    trace = planner.plan(
        query, registry_dir, max_cost=max_cost, min_trust=min_trust, allowed_permissions=frozenset(allowed_permissions), registry_backend=backend
    )
    if not trace.chosen:
        _print_candidates(trace)
        console.print(f"[bold red]{escape(trace.reason)}[/bold red]")
        raise SystemExit(1)
    console.print(f"[bold]{escape(trace.reason)}[/bold]")

    arguments = _parse_kv_args(arg_pairs)
    console.print(f"executing {escape(trace.chosen['id'])}@{escape(trace.chosen['version'])} with arguments {escape(str(arguments))} ...")
    result = runtime.execute(trace.chosen, arguments)
    history.record_execution(
        trace.chosen["id"], trace.chosen["version"], success=not result.is_error, latency_ms=result.latency_ms, registry_dir=registry_dir
    )
    console.print(f"[bold green]result[/bold green] ({result.latency_ms:.0f}ms): {escape(str(result.output))}")

    if sign_receipt_key:
        private_key = signing.load_private_key(sign_receipt_key)
        backend_v = verification.SignedLogVerification(registry_dir)
        receipt = backend_v.record(trace.chosen["id"], trace.chosen["version"], arguments, result.output, result.latency_ms, private_key)
        console.print(f"[green]receipt recorded[/green] for {escape(trace.chosen['id'])}@{escape(trace.chosen['version'])} (chain hash {escape(receipt.receipt_hash()[:12])}...)")


@main.command()
@click.argument("query")
@click.option("--model", default=llm_planner.DEFAULT_MODEL, show_default=True, help="OpenRouter model id — defaults to a free-tier model so this doesn't spend money unless you opt into a paid one.")
@click.option("--max-cost", type=float, default=None)
@click.option("--min-trust", type=float, default=None)
@click.option(
    "--allow-permission",
    "allowed_permissions",
    multiple=True,
    help="Permission the chosen capability is allowed to declare (repeatable). Omit entirely to "
    "only run capabilities that declare no permissions at all — secure by default.",
)
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Route against a remote tf registry-server instead of a local directory.")
@click.option("--dry-run", is_flag=True, help="Show what the model chose without actually executing it.")
def ask(
    query: str,
    model: str,
    max_cost: float | None,
    min_trust: float | None,
    allowed_permissions: tuple[str, ...],
    registry_dir: Path,
    registry_url: str | None,
    dry_run: bool,
) -> None:
    """Translate a natural-language QUERY into a capability_id + arguments via an LLM
    (OpenRouter), then plan and execute it exactly like `tf run` — a hallucinated
    capability or argument is caught by schema/registry checks before anything runs,
    never executed on faith."""
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        err_console.print("[bold red]OPENROUTER_API_KEY is not set[/bold red] — export it in your shell first (never pass it as a CLI argument, that leaks into shell history).")
        raise SystemExit(1)

    backend = RemoteRegistry(registry_url) if registry_url else None
    contracts = backend.list_all() if backend else registry.list_all(registry_dir)
    if not contracts:
        err_console.print(f"[bold red]no published capabilities[/bold red] at {escape(registry_url or str(registry_dir))}")
        raise SystemExit(1)

    provider = llm_planner.OpenRouterProvider(api_key, model=model)
    try:
        llm_plan = llm_planner.translate_query(query, contracts, provider)
    except llm_planner.LlmRoutingError as e:
        err_console.print(f"[bold red]LLM routing failed[/bold red]: {escape(str(e))}")
        raise SystemExit(1) from e

    if llm_plan.capability_id is None:
        console.print(f"[yellow]model found no matching capability for[/yellow] {escape(query)!r}")
        raise SystemExit(1)

    console.print(f"model chose [bold]{escape(llm_plan.capability_id)}[/bold] with arguments {escape(str(llm_plan.arguments))}")

    trace = planner.plan(
        llm_plan.capability_id,
        registry_dir,
        max_cost=max_cost,
        min_trust=min_trust,
        allowed_permissions=frozenset(allowed_permissions),
        allowed_capability_ids=frozenset({llm_plan.capability_id}),
        registry_backend=backend,
    )
    if not trace.chosen:
        _print_candidates(trace)
        console.print(f"[bold red]{escape(trace.reason)}[/bold red]")
        raise SystemExit(1)
    console.print(f"[bold]{escape(trace.reason)}[/bold]")

    if dry_run:
        console.print("[yellow]--dry-run[/yellow]: not executing.")
        return

    result = runtime.execute(trace.chosen, llm_plan.arguments)
    history.record_execution(
        trace.chosen["id"], trace.chosen["version"], success=not result.is_error, latency_ms=result.latency_ms, registry_dir=registry_dir
    )
    console.print(f"[bold green]result[/bold green] ({result.latency_ms:.0f}ms): {escape(str(result.output))}")


@main.command()
@click.argument("query")
@click.option("--arg", "arg_pairs", multiple=True, help="key=value input argument (repeatable).")
@click.option("--runs", type=int, default=5, show_default=True)
@click.option(
    "--allow-permission",
    "allowed_permissions",
    multiple=True,
    help="Permission the chosen capability is allowed to declare (repeatable). Omit entirely to "
    "only benchmark capabilities that declare no permissions at all — secure by default.",
)
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def benchmark(query: str, arg_pairs: tuple[str, ...], runs: int, allowed_permissions: tuple[str, ...], registry_dir: Path) -> None:
    """Actually execute the chosen capability N times and report measured latency,
    compared against the contract's self-declared latency figures."""
    trace = planner.plan(query, registry_dir, allowed_permissions=frozenset(allowed_permissions))
    if not trace.chosen:
        _print_candidates(trace)
        console.print(f"[red]{escape(trace.reason)}[/red]")
        raise SystemExit(1)

    contract = trace.chosen
    arguments = _parse_kv_args(arg_pairs)
    latencies = []
    errors = 0
    # execute_batch() reuses one live connection across all `runs` calls
    # instead of spawning a fresh subprocess per call — the actual fix for
    # benchmark's per-call spawn overhead, not just a measurement of it.
    for i, result in enumerate(runtime.execute_batch(contract, [arguments] * runs)):
        latencies.append(result.latency_ms)
        errors += int(result.is_error)
        history.record_execution(
            contract["id"], contract["version"], success=not result.is_error, latency_ms=result.latency_ms, registry_dir=registry_dir
        )
        console.print(f"  run {i + 1}/{runs}: {result.latency_ms:.0f}ms")

    latencies.sort()
    p50 = statistics.median(latencies)
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]

    declared_p50 = contract.get("quality", {}).get("latency_p50_ms")
    declared_p95 = contract.get("quality", {}).get("latency_p95_ms")

    console.print()
    console.print(f"measured p50={p50:.0f}ms  p95={p95:.0f}ms  errors={errors}/{runs}")
    console.print(f"declared  p50={declared_p50}ms  p95={declared_p95}ms")
    if declared_p50 and p50 > declared_p50 * 2:
        console.print(
            "[yellow]measured latency is more than 2x the declared figure — "
            "declared quality numbers should be treated as unverified until benchmarked[/yellow]"
        )


@main.group(name="behavior")
def behavior_group() -> None:
    """Behavior Contract commands — govern how an agent may use published capabilities."""


@behavior_group.command(name="validate")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def behavior_validate(path: str, registry_dir: Path) -> None:
    """Validate a Behavior Contract: schema, that every allowed capability is
    published, and risk parity between the contract's risk_level and the
    implied risk of everything it allows."""
    try:
        contract = behavior_lib.load_and_validate(path, registry_dir)
    except behavior_lib.BehaviorContractError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)
    console.print(f"[green]VALID[/green] {escape(path)} ({escape(contract['contract_id'])}@{escape(contract['version'])})")


@behavior_group.command(name="inspect")
@click.argument("path", type=click.Path(exists=True))
def behavior_inspect(path: str) -> None:
    """Render a Behavior Contract, distinguishing enforced fields from declared-only ones."""
    contract = behavior_lib.load_behavior_contract_file(path)
    behavior_lib.validate_schema(contract)
    console.print(behavior_lib.render(contract))


@behavior_group.command(name="sign")
@click.argument("path", type=click.Path(exists=True))
@click.option("--key", "key_path", type=click.Path(exists=True, path_type=Path), required=True, help="Private key .pem to sign with.")
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Output path (default: overwrite PATH).")
def behavior_sign(path: str, key_path: Path, out: Path | None) -> None:
    """Sign a Behavior Contract with an Ed25519 private key — optional, but
    a signed contract used as a delegation parent gets real tamper
    detection: `tf behavior validate` on any delegate pointing at it will
    reject a signature that no longer matches the (possibly altered)
    content."""
    contract = behavior_lib.load_behavior_contract_file(path)
    private_key = signing.load_private_key(key_path)
    signed = signing.sign_contract(contract, private_key)
    dest = out or Path(path)
    dest.write_text(yaml.safe_dump(signed, sort_keys=False), encoding="utf-8")
    console.print(f"[green]signed[/green] {escape(str(dest))} with {escape(str(key_path))}")


@behavior_group.command(name="verify")
@click.argument("path", type=click.Path(exists=True))
def behavior_verify(path: str) -> None:
    """Verify a Behavior Contract's embedded Ed25519 signature."""
    contract = behavior_lib.load_behavior_contract_file(path)
    result = signing.verify_contract(contract)
    if result.valid:
        console.print(f"[green]VALID SIGNATURE[/green] {escape(path)}")
        console.print(f"  public key: {escape(result.public_key_b64 or '')}")
        console.print(f"  signed at:  {escape(result.signed_at or '')}")
    else:
        err_console.print(f"[red]INVALID[/red] {escape(path)}: {escape(result.reason)}")
        raise SystemExit(1)


@behavior_group.command(name="run")
@click.argument("path", type=click.Path(exists=True))
@click.argument("query")
@click.option("--arg", "arg_pairs", multiple=True, help="key=value input argument (repeatable).")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option(
    "--approve",
    is_flag=True,
    help="Grant human-in-the-loop approval for this single call, if the contract's governance.hitl_required is true.",
)
def behavior_run(path: str, query: str, arg_pairs: tuple[str, ...], registry_dir: Path, approve: bool) -> None:
    """Load a Behavior Contract, then plan and execute QUERY within its
    allowed-capabilities/permissions/budget/risk constraints (one call =
    one BehaviorSession)."""
    try:
        contract = behavior_lib.load_and_validate(path, registry_dir)
    except behavior_lib.BehaviorContractError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)

    session = behavior_lib.BehaviorSession(contract, registry_dir=registry_dir, approve=lambda cap_id, args: approve)
    arguments = _parse_kv_args(arg_pairs)
    try:
        result = session.run(query, arguments)
    except behavior_lib.BehaviorViolation as e:
        err_console.print(f"[red]refused[/red]: {escape(str(e))}")
        raise SystemExit(1)
    console.print(f"[bold green]result[/bold green] ({result.latency_ms:.0f}ms): {escape(str(result.output))}")


@main.group(name="execution")
def execution_group() -> None:
    """Execution Contract commands — pin down exactly how one specific run should go."""


@execution_group.command(name="validate")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def execution_validate(path: str, registry_dir: Path) -> None:
    """Validate an Execution Contract: schema, that intent.capability_id is
    published, and that its declared cost/trust meet constraints.max_cost_usd/min_trust."""
    try:
        contract = execution_contract_lib.load_and_validate(path, registry_dir)
    except execution_contract_lib.ExecutionContractError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)
    console.print(f"[green]VALID[/green] {escape(path)} ({escape(contract['execution_id'])}@{escape(contract['version'])})")


@execution_group.command(name="inspect")
@click.argument("path", type=click.Path(exists=True))
def execution_inspect(path: str) -> None:
    """Render an Execution Contract."""
    contract = execution_contract_lib.load_execution_contract_file(path)
    execution_contract_lib.validate_schema(contract)
    console.print(execution_contract_lib.render(contract))


@execution_group.command(name="run")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON.")
def execution_run(path: str, registry_dir: Path, as_json: bool) -> None:
    """Resolve, validate, and actually execute an Execution Contract, then
    check the measured latency and validation.output_schema against what
    actually happened — not just whether the protocol call errored."""
    try:
        contract = execution_contract_lib.load_and_validate(path, registry_dir)
    except execution_contract_lib.ExecutionContractError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)

    outcome = execution_contract_lib.run_execution_contract(contract, registry_dir)
    if as_json:
        console.print_json(outcome.to_json())
        if not outcome.succeeded:
            raise SystemExit(1)
        return

    console.print(f"result ({outcome.result.latency_ms:.0f}ms): {escape(str(outcome.result.output))}")
    if outcome.latency_violation:
        console.print(f"[red]{escape(outcome.latency_violation)}[/red]")
    for err in outcome.validation_errors:
        console.print(f"[red]validation failed: {escape(err)}[/red]")
    if outcome.succeeded:
        console.print("[bold green]succeeded[/bold green]")
    else:
        console.print("[bold red]did not meet this run's own success criteria[/bold red]")
        raise SystemExit(1)


@main.group(name="registry-server")
def registry_server_group() -> None:
    """Intelligence Fabric first slice — run a real HTTP registry server other machines can point --registry-url at."""


@registry_server_group.command(name="start")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=8420, show_default=True)
def registry_server_start(registry_dir: Path, host: str, port: int) -> None:
    """Run a registry server in the foreground (Ctrl+C to stop). Storage is
    still a local directory of *.yaml files — the network boundary is what's
    new, not the storage mechanism (see registry_server.py's module docstring)."""
    server = RegistryServer(registry_dir=registry_dir, host=host, port=port)
    console.print(f"[green]registry server listening[/green] on {escape(server.url)} (storage: {escape(str(registry_dir))})")
    console.print("Point clients at it with --registry-url " + server.url + " — Ctrl+C to stop.")
    server.serve_forever()


@main.group(name="swarm")
def swarm_group() -> None:
    """Swarm Contract commands — a fixed, declared multi-agent pipeline with real output-to-input handoff between steps."""


@swarm_group.command(name="validate")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def swarm_validate(path: str, registry_dir: Path) -> None:
    """Validate a Swarm Contract: schema, and that every declared agent's Behavior Contract itself resolves and validates."""
    try:
        swarm_contract = swarm_lib.load_and_validate(path)
        swarm_lib.SwarmSession(swarm_contract, registry_dir=registry_dir, base_dir=Path(path).parent)
    except (swarm_lib.SwarmContractError, behavior_lib.BehaviorContractError) as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)
    console.print(
        f"[green]VALID[/green] {escape(path)} ({escape(swarm_contract['swarm_id'])}@{escape(swarm_contract['version'])}) "
        f"— {len(swarm_contract['agents'])} agent(s), {len(swarm_contract['pipeline'])} step(s)"
    )


@swarm_group.command(name="inspect")
@click.argument("path", type=click.Path(exists=True))
def swarm_inspect(path: str) -> None:
    """Render a Swarm Contract's agents and pipeline."""
    swarm_contract = swarm_lib.load_swarm_contract_file(path)
    swarm_lib.validate_schema(swarm_contract)
    console.print(swarm_lib.render(swarm_contract))


@swarm_group.command(name="run")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--json", "as_json", is_flag=True, help="Print each step's result as JSON.")
def swarm_run(path: str, registry_dir: Path, as_json: bool) -> None:
    """Run every step of a Swarm Contract's pipeline for real, in order —
    later steps' arguments can reference an earlier step's real output via
    {{step_name.field.path}} placeholders."""
    try:
        session = swarm_lib.session_from_file(path, registry_dir=registry_dir)
    except (swarm_lib.SwarmContractError, behavior_lib.BehaviorContractError) as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)

    try:
        step_results = session.run_pipeline()
    except (swarm_lib.SwarmExecutionError, behavior_lib.BehaviorViolation) as e:
        err_console.print(f"[red]pipeline failed[/red]: {escape(str(e))}")
        raise SystemExit(1)

    any_error = False
    for step_result in step_results:
        if as_json:
            console.print_json(
                json.dumps(
                    {
                        "step": step_result.step,
                        "agent": step_result.agent,
                        "capability": step_result.capability_id,
                        "is_error": step_result.result.is_error,
                        "output": step_result.result.output,
                        "latency_ms": step_result.result.latency_ms,
                    }
                )
            )
        else:
            status = "[red]error[/red]" if step_result.result.is_error else "[green]ok[/green]"
            step_label = escape(f"[{step_result.step}]")
            console.print(
                f"{step_label} {escape(step_result.agent)} ran {escape(step_result.capability_id)} "
                f"({step_result.result.latency_ms:.0f}ms) {status}: {escape(str(step_result.result.output))}"
            )
        any_error = any_error or step_result.result.is_error

    if any_error:
        raise SystemExit(1)


@main.group(name="graph")
def graph_group() -> None:
    """Capability Graph commands — real dependency resolution over the `dependencies` field."""


@graph_group.command(name="show")
@click.argument("capability_id")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def graph_show(capability_id: str, registry_dir: Path) -> None:
    """Render CAPABILITY_ID's real relationship graph: `dependencies`
    (ENFORCED at Planner selection time — an unresolved one is also a real
    rejection reason, not just a warning here), `specializes`, and
    `composes` (both descriptive/taxonomic, not enforced — see
    capability_graph.py's module docstring for why). All three are rendered
    the same way: a real tree over what's actually published, with an
    unresolved target flagged rather than silently followed."""
    from rich.tree import Tree

    all_contracts = registry.list_all(registry_dir)
    by_id = {c["id"]: c for c in all_contracts}

    if capability_id not in by_id:
        err_console.print(f"[red]no published capability[/red] '{escape(capability_id)}' in {escape(str(registry_dir))}")
        raise SystemExit(1)

    def _render_tree(title: str, graph: dict[str, list[str]]) -> None:
        cycles = capability_graph.detect_cycles(graph)

        def _add_children(tree: "Tree", node_id: str, ancestors: frozenset[str]) -> None:
            for member_id in graph.get(node_id, []):
                if member_id in ancestors:
                    tree.add(f"[red]{escape(member_id)} (cycle — stopping here)[/red]")
                elif not registry.search(member_id, registry_dir):
                    tree.add(f"[red]{escape(member_id)} (MISSING — not published)[/red]")
                else:
                    branch = tree.add(escape(member_id))
                    _add_children(branch, member_id, ancestors | {node_id})

        console.print(f"[bold]{escape(title)}[/bold]")
        root = Tree(escape(capability_id))
        _add_children(root, capability_id, frozenset())
        console.print(root)
        if cycles:
            console.print("[red]cycles detected in the published registry:[/red]")
            for cycle in cycles:
                console.print(f"  {' -> '.join(escape(c) for c in cycle)}")

    _render_tree("Dependencies [enforced: Planner rejects an unresolved one]", capability_graph.build_dependency_graph(all_contracts))

    console.print()
    _render_tree("Composes [descriptive, not enforced]", capability_graph.build_composes_graph(all_contracts))

    console.print()
    specializes_graph = capability_graph.build_specializes_graph(all_contracts)
    if specializes_graph.get(capability_id):
        _render_tree("Specializes [descriptive, not enforced]", specializes_graph)
    else:
        console.print("[bold]Specializes [descriptive, not enforced][/bold]")
        console.print(f"  {escape(capability_id)} does not declare a specializes target")

    specialized_by = capability_graph.list_specializations(capability_id, all_contracts)
    console.print(f"[bold]Specialized by[/bold] {len(specialized_by)} capability(ies): {', '.join(escape(c) for c in specialized_by) or '—'}")


def _resolve_receipt_target(capability_id: str, version: str | None, registry_dir: Path) -> str:
    """Receipts are keyed by an exact capability_id@version, same as
    Execution Contract's resolution — if version is omitted, resolve it to
    the latest published version via the registry, the same lookup
    `registry.get()` already does elsewhere."""
    contract = registry.get(capability_id, version, registry_dir)
    if contract is None:
        err_console.print(f"[red]no published capability[/red] '{escape(capability_id)}'{f'@{escape(version)}' if version else ''} in {escape(str(registry_dir))}")
        raise SystemExit(1)
    return contract["version"]


@main.group(name="receipts")
def receipts_group() -> None:
    """Tool Receipts commands — lightweight signed attestations of what a capability call actually did, chained per capability@version so tampering is detectable."""


@receipts_group.command(name="chain")
@click.argument("capability_id")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def receipts_chain(capability_id: str, version: str | None, registry_dir: Path) -> None:
    """List every recorded Tool Receipt for CAPABILITY_ID, oldest first."""
    resolved_version = _resolve_receipt_target(capability_id, version, registry_dir)
    backend = verification.SignedLogVerification(registry_dir)
    chain = backend.chain(capability_id, resolved_version)
    if not chain:
        console.print(f"[yellow]no receipts recorded[/yellow] for {escape(capability_id)}@{escape(resolved_version)}")
        return
    table = Table(title=f"Tool Receipts: {capability_id}@{resolved_version}")
    table.add_column("timestamp")
    table.add_column("latency_ms")
    table.add_column("inputs_hash")
    table.add_column("output_hash")
    for r in chain:
        table.add_row(r.timestamp, f"{r.latency_ms:.0f}", r.inputs_hash[:16] + "...", r.output_hash[:16] + "...")
    console.print(table)


@receipts_group.command(name="verify")
@click.argument("capability_id")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def receipts_verify(capability_id: str, version: str | None, registry_dir: Path) -> None:
    """Verify CAPABILITY_ID's receipt chain: every signature is genuinely
    valid, and no entry has been altered, reordered, or deleted."""
    resolved_version = _resolve_receipt_target(capability_id, version, registry_dir)
    backend = verification.SignedLogVerification(registry_dir)
    result = backend.verify_chain(capability_id, resolved_version)
    if result.valid:
        console.print(f"[bold green]VALID[/bold green]: {escape(result.reason)}")
    else:
        console.print(f"[bold red]INVALID[/bold red]: {escape(result.reason)}")
        raise SystemExit(1)


@main.group(name="bom")
def bom_group() -> None:
    """AI-BOM commands — a real, generated Bill of Materials for a published Capability Contract, CycloneDX-shaped."""


@bom_group.command(name="show")
@click.argument("capability_id")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--sign", "sign_key", type=click.Path(exists=True, path_type=Path), default=None, help="Private key .pem — sign the generated BOM (Ed25519, same mechanism as `tf sign`).")
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Write the BOM JSON to this file instead of printing it.")
def bom_show(capability_id: str, version: str | None, registry_dir: Path, sign_key: Path | None, out: Path | None) -> None:
    """Render CAPABILITY_ID's AI-BOM: the wrapped server/agent, any declared
    model/training-data provenance, and real capability dependencies (same
    resolution the Planner already enforces), CycloneDX-shaped."""
    contract = registry.get(capability_id, version, registry_dir)
    if contract is None:
        err_console.print(f"[red]no published capability[/red] '{escape(capability_id)}'{f'@{escape(version)}' if version else ''} in {escape(str(registry_dir))}")
        raise SystemExit(1)

    bom = bom_lib.build_bom(contract, registry_dir)
    if sign_key:
        private_key = signing.load_private_key(sign_key)
        bom = signing.sign_contract(bom, private_key)

    output = json.dumps(bom, indent=2)
    if out:
        out.write_text(output, encoding="utf-8")
        console.print(f"[green]wrote[/green] {escape(str(out))}")
    else:
        console.print_json(output)


@bom_group.command(name="diff")
@click.argument("bom_file", type=click.Path(exists=True, path_type=Path))
@click.argument("capability_id")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def bom_diff(bom_file: Path, capability_id: str, version: str | None, registry_dir: Path) -> None:
    """Compare a previously-generated BOM_FILE against a freshly-regenerated
    AI-BOM for CAPABILITY_ID right now, catching metadata drift since the
    old BOM was signed/generated — wraps/dependencies/license/
    model_dependency/training_data_ref changes are all detected. Exits 1
    if anything changed, so this is usable as a CI-style check. Does NOT
    catch a wrapped server behaving differently from what it declares at
    runtime — see SECURITY.md for that honest boundary."""
    old_bom = json.loads(bom_file.read_text(encoding="utf-8"))

    contract = registry.get(capability_id, version, registry_dir)
    if contract is None:
        err_console.print(f"[red]no published capability[/red] '{escape(capability_id)}'{f'@{escape(version)}' if version else ''} in {escape(str(registry_dir))}")
        raise SystemExit(1)
    new_bom = bom_lib.build_bom(contract, registry_dir)

    diff = bom_lib.diff_bom(old_bom, new_bom)
    if not diff["changed"]:
        console.print(f"[bold green]NO DRIFT[/bold green]: {escape(str(bom_file))} still matches {escape(capability_id)}'s current state")
        return

    console.print(f"[bold red]DRIFT DETECTED[/bold red] between {escape(str(bom_file))} and {escape(capability_id)}'s current state:")
    for field, change in diff["metadata_changes"].items():
        console.print(f"  metadata.{escape(field)}: {escape(str(change['old']))} -> {escape(str(change['new']))}")
    for c in diff["added_components"]:
        console.print(f"  [green]+ added[/green] {escape(c['bom-ref'])}")
    for c in diff["removed_components"]:
        console.print(f"  [red]- removed[/red] {escape(c['bom-ref'])}")
    for c in diff["changed_components"]:
        console.print(f"  [yellow]~ changed[/yellow] {escape(c['bom-ref'])}: {escape(str(c['old']))} -> {escape(str(c['new']))}")
    raise SystemExit(1)


@main.group(name="eval")
def eval_group() -> None:
    """Eval Suite commands — real evaluation engineering: a genuinely measured pass rate for a capability's correctness or tf ask's NL routing accuracy, instead of a self-declared quality.benchmarks number."""


@eval_group.command(name="validate")
@click.argument("path", type=click.Path(exists=True))
def eval_validate(path: str) -> None:
    """Validate an Eval Suite file against the schema."""
    try:
        eval_suite = eval_lib.load_and_validate(path)
    except eval_lib.EvalSuiteError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)
    console.print(
        f"[green]VALID[/green] {escape(path)} ({escape(eval_suite['eval_id'])}@{escape(eval_suite['version'])}, "
        f"kind={escape(eval_suite['kind'])}, {len(eval_suite['cases'])} case(s))"
    )


@eval_group.command(name="run")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Evaluate against a remote tf registry-server instead of a local directory.")
@click.option("--model", default=llm_planner.DEFAULT_MODEL, show_default=True, help="OpenRouter model id — kind: ask evals only.")
@click.option(
    "--update-contract",
    "update_contract_path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="kind: capability only — write the real measured pass rate into this Capability Contract file's quality.benchmarks.",
)
@click.option("--json", "as_json", is_flag=True, help="Print the Eval Report as JSON.")
def eval_run(
    path: str, registry_dir: Path, registry_url: str | None, model: str, update_contract_path: Path | None, as_json: bool
) -> None:
    """Run PATH's Eval Suite for real and report a measured pass rate per case.
    Exits 1 if any case fails, so this is usable as a CI-style check."""
    try:
        eval_suite = eval_lib.load_and_validate(path)
    except eval_lib.EvalSuiteError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)

    kind = eval_suite["kind"]
    backend = RemoteRegistry(registry_url) if registry_url else None

    if kind == "capability":
        report = eval_lib.run_capability_eval(eval_suite, registry_dir, registry_backend=backend)
    elif kind == "ask":
        if update_contract_path:
            err_console.print("[bold red]--update-contract only applies to kind: capability evals[/bold red] (kind: ask measures router accuracy, not one capability's own quality)")
            raise SystemExit(1)
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            err_console.print("[bold red]OPENROUTER_API_KEY is not set[/bold red] — export it in your shell first (never pass it as a CLI argument).")
            raise SystemExit(1)
        contracts = backend.list_all() if backend else registry.list_all(registry_dir)
        provider = llm_planner.OpenRouterProvider(api_key, model=model)
        report = eval_lib.run_ask_eval(eval_suite, contracts, provider)
    else:
        err_console.print(f"[red]unknown eval kind[/red] '{escape(kind)}'")
        raise SystemExit(1)

    if as_json:
        console.print_json(report.to_json())
    else:
        table = Table(title=f"Eval Report — {report.eval_id}@{report.version} ({report.kind})")
        table.add_column("case")
        table.add_column("result")
        table.add_column("detail")
        for c in report.case_results:
            flag = "[green]PASS[/green]" if c.passed else "[red]FAIL[/red]"
            table.add_row(escape(c.name), flag, escape(c.detail))
        console.print(table)
        console.print(f"[bold]{report.passed}/{report.total} passed ({report.pass_rate * 100:.1f}%)[/bold]")

    if update_contract_path:
        updated = eval_lib.update_quality_benchmarks(update_contract_path, report)
        update_contract_path.write_text(yaml.safe_dump(updated, sort_keys=False), encoding="utf-8")
        console.print(
            f"[green]updated[/green] {escape(str(update_contract_path))}'s quality.benchmarks "
            f"with real measured score {report.pass_rate:.3f} (n={report.total})"
        )

    if report.passed < report.total:
        raise SystemExit(1)


@main.command(name="compile")
@click.argument("capability_id")
@click.option("--target", required=True, type=click.Choice(compiler_lib.SUPPORTED_TARGETS), help="Target framework to generate code for.")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Write generated code to this file instead of printing it.")
def compile_cmd(capability_id: str, target: str, version: str | None, registry_dir: Path, out: Path | None) -> None:
    """Generate real, working --target framework code wrapping a published
    capability. One direction (contract -> code), one capability at a time —
    not a full multi-tool agent-graph translator (see compiler.py)."""
    contract = registry.get(capability_id, version, registry_dir)
    if contract is None:
        err_console.print(f"[red]no published capability[/red] '{escape(capability_id)}'{f'@{escape(version)}' if version else ''} in {escape(str(registry_dir))}")
        raise SystemExit(1)

    try:
        code = compiler_lib.compile_capability(contract, target)
    except compiler_lib.CompilerError as e:
        err_console.print(f"[bold red]compile failed[/bold red]: {escape(str(e))}")
        raise SystemExit(1)

    if out:
        out.write_text(code, encoding="utf-8")
        console.print(f"[green]wrote[/green] {escape(str(out))}")
    else:
        # click.echo, not console.print: Rich's Console word-wraps printed
        # text to the terminal width, which would insert real newlines into
        # piped/redirected code output and silently corrupt it.
        click.echo(code)


@main.group(name="repro")
def repro_group() -> None:
    """Reproducibility Manifest commands — freeze exactly what one real capability call did, then replay it later to check whether the contract has drifted and the output still matches."""


@repro_group.command(name="validate")
@click.argument("path", type=click.Path(exists=True))
def repro_validate(path: str) -> None:
    """Validate a Reproducibility Manifest file against the schema."""
    try:
        manifest = reproducibility_lib.load_and_validate(path)
    except reproducibility_lib.ReproducibilityError as e:
        err_console.print(f"[red]INVALID[/red] {escape(path)}")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)
    console.print(f"[green]VALID[/green] {escape(path)} ({escape(manifest['manifest_id'])}@{escape(manifest['version'])})")


@repro_group.command(name="inspect")
@click.argument("path", type=click.Path(exists=True))
def repro_inspect(path: str) -> None:
    """Render a Reproducibility Manifest."""
    manifest = reproducibility_lib.load_manifest_file(path)
    reproducibility_lib.validate_schema(manifest)
    console.print(reproducibility_lib.render(manifest))


@repro_group.command(name="freeze")
@click.argument("capability_id")
@click.option("--arg", "arg_pairs", multiple=True, help="key=value input argument (repeatable).")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--model", "model_identifier", default=None, help="Exact model identifier, if this call was originally routed via `tf ask` — pin the model, not a floating alias.")
@click.option("--query", default=None, help="Original natural-language query, if this call was originally routed via `tf ask`.")
@click.option("--description", default=None)
@click.option("--manifest-id", default=None, help="Defaults to repro.<capability_id>.")
@click.option("--sign-key", type=click.Path(exists=True, path_type=Path), default=None, help="Private key .pem — sign the manifest AND record a Tool Receipt for this execution (same key, same mechanism as `tf run --sign-receipt`).")
@click.option("--out", type=click.Path(path_type=Path), required=True, help="Where to write the (possibly signed) manifest YAML.")
def repro_freeze(
    capability_id: str,
    arg_pairs: tuple[str, ...],
    version: str | None,
    registry_dir: Path,
    model_identifier: str | None,
    query: str | None,
    description: str | None,
    manifest_id: str | None,
    sign_key: Path | None,
    out: Path,
) -> None:
    """Execute CAPABILITY_ID for real right now and freeze the result into a
    signed Reproducibility Manifest: the exact capability@version, a hash of
    its contract's current content, the exact arguments, and a hash of the
    exact output — everything `tf repro replay` needs to check months later
    whether this still reproduces."""
    arguments = _parse_kv_args(arg_pairs)
    private_key = signing.load_private_key(sign_key) if sign_key else None
    try:
        manifest, result = reproducibility_lib.freeze(
            capability_id,
            arguments,
            registry_dir,
            version=version,
            manifest_id=manifest_id,
            description=description,
            model_identifier=model_identifier,
            query=query,
            record_receipt_key=private_key,
        )
    except reproducibility_lib.ReproducibilityError as e:
        err_console.print("[bold red]freeze failed[/bold red]")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)

    if private_key:
        manifest = signing.sign_contract(manifest, private_key)

    out.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    console.print(f"[bold green]frozen[/bold green] ({result.latency_ms:.0f}ms): {escape(str(result.output))}")
    console.print(f"[green]wrote[/green] {escape(str(out))}")


@repro_group.command(name="replay")
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--sign-key", type=click.Path(exists=True, path_type=Path), default=None, help="Private key .pem — record a Tool Receipt for this replay execution too.")
@click.option("--json", "as_json", is_flag=True, help="Print the replay result as JSON.")
def repro_replay(path: str, registry_dir: Path, sign_key: Path | None, as_json: bool) -> None:
    """Re-execute a frozen Reproducibility Manifest for real and report
    whether the pinned capability's contract has drifted since freezing and
    whether the output hash still matches. Exits 1 if it isn't reproducible."""
    manifest = reproducibility_lib.load_manifest_file(path)
    reproducibility_lib.validate_schema(manifest)
    private_key = signing.load_private_key(sign_key) if sign_key else None

    try:
        outcome = reproducibility_lib.replay(manifest, registry_dir, record_receipt_key=private_key)
    except reproducibility_lib.ReproducibilityError as e:
        err_console.print("[bold red]replay failed[/bold red]")
        for msg in e.errors:
            err_console.print(f"  - {escape(msg)}")
        raise SystemExit(1)

    if as_json:
        console.print_json(outcome.to_json())
        if not outcome.reproducible:
            raise SystemExit(1)
        return

    console.print(f"result ({outcome.result.latency_ms:.0f}ms): {escape(str(outcome.result.output))}")
    console.print(f"contract drift: {'[red]YES[/red]' if not outcome.contract_match else '[green]none[/green]'}")
    console.print(f"output match:   {'[green]yes[/green]' if outcome.output_match else '[red]NO[/red]'}")
    if outcome.reproducible:
        console.print("[bold green]REPRODUCIBLE[/bold green]")
    else:
        console.print("[bold red]NOT REPRODUCIBLE[/bold red]")
        raise SystemExit(1)


@main.group(name="passport")
def passport_group() -> None:
    """Capability Passport commands — one aggregated view of everything ThinkingFabric already computes about a capability: identity, trust, evaluations, permissions, SBOM, Capability Graph position, and Tool Receipts."""


@passport_group.command(name="show")
@click.argument("capability_id")
@click.option("--version", default=None, help="Defaults to the latest published version.")
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--registry-url", default=None, help="Look up against a remote tf registry-server instead of a local directory.")
@click.option("--json", "as_json", is_flag=True, help="Print the passport as JSON.")
def passport_show(capability_id: str, version: str | None, registry_dir: Path, registry_url: str | None, as_json: bool) -> None:
    """Answer "can I trust this capability?" in one place: computed Trust
    Score, real evaluations, permissions, SBOM, Capability Graph position
    (dependencies/specializes/composes), and the Tool Receipt chain —
    every value computed by an existing command, aggregated here so an
    enterprise doesn't have to run five of them separately."""
    backend = RemoteRegistry(registry_url) if registry_url else None
    contract = backend.get(capability_id, version) if backend else registry.get(capability_id, version, registry_dir)
    if contract is None:
        err_console.print(f"[red]no published capability[/red] '{escape(capability_id)}'{f'@{escape(version)}' if version else ''} in {escape(registry_url or str(registry_dir))}")
        raise SystemExit(1)

    passport = passport_lib.build_passport(contract, registry_dir, registry_backend=backend)
    if as_json:
        console.print_json(json.dumps(passport, indent=2))
        return
    for table in passport_lib.render(passport):
        console.print(table)


if __name__ == "__main__":
    main()

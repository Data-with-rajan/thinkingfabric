"""The `tf` command line tool — see README.md Quickstart."""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from thinkingfabric import planner, registry, runtime
from thinkingfabric.contract import load_and_validate
from thinkingfabric.profile import render as render_profile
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
@click.argument("path", type=click.Path(exists=True))
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def publish(path: str, registry_dir: Path) -> None:
    """Validate and publish a contract into the local registry."""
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
def search(query: str, registry_dir: Path) -> None:
    """Search the local registry by capability id (dot-hierarchy prefix match)."""
    matches = registry.search(query, registry_dir)
    if not matches:
        console.print(f"no capability matching '{escape(query)}' in {escape(str(registry_dir))}")
        return
    for c in matches:
        console.print(render_profile(c))


@main.command()
@click.argument("query")
@click.option("--max-cost", type=float, default=None)
@click.option("--min-trust", type=float, default=None)
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
@click.option("--json", "as_json", is_flag=True, help="Print the Execution Trace as JSON.")
def plan(query: str, max_cost: float | None, min_trust: float | None, registry_dir: Path, as_json: bool) -> None:
    """Rank registry candidates for QUERY and print the Execution Trace explaining the pick."""
    trace = planner.plan(query, registry_dir, max_cost=max_cost, min_trust=min_trust)
    if as_json:
        console.print_json(trace.to_json())
        return
    for c in trace.candidates:
        flag = "[green]OK[/green]" if c.meets_constraints else f"[red]rejected[/red] ({escape(c.rejection_reason or '')})"
        console.print(f"  {escape(c.id)}@{escape(c.version)}  trust={c.computed_trust}  cost={c.cost_per_call_usd}  {flag}")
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
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def run(query: str, arg_pairs: tuple[str, ...], max_cost: float | None, min_trust: float | None, registry_dir: Path) -> None:
    """Plan QUERY, then actually execute the chosen capability via its wrapped MCP server."""
    trace = planner.plan(query, registry_dir, max_cost=max_cost, min_trust=min_trust)
    console.print(f"[bold]{escape(trace.reason)}[/bold]")
    if not trace.chosen:
        raise SystemExit(1)

    arguments = _parse_kv_args(arg_pairs)
    console.print(f"executing {escape(trace.chosen['id'])}@{escape(trace.chosen['version'])} with arguments {escape(str(arguments))} ...")
    result = runtime.execute(trace.chosen, arguments)
    console.print(f"[bold green]result[/bold green] ({result.latency_ms:.0f}ms): {escape(str(result.output))}")


@main.command()
@click.argument("query")
@click.option("--arg", "arg_pairs", multiple=True, help="key=value input argument (repeatable).")
@click.option("--runs", type=int, default=5, show_default=True)
@click.option("--registry-dir", type=click.Path(path_type=Path), default=registry.DEFAULT_REGISTRY_DIR, show_default=True)
def benchmark(query: str, arg_pairs: tuple[str, ...], runs: int, registry_dir: Path) -> None:
    """Actually execute the chosen capability N times and report measured latency,
    compared against the contract's self-declared latency figures."""
    trace = planner.plan(query, registry_dir)
    if not trace.chosen:
        console.print(f"[red]{escape(trace.reason)}[/red]")
        raise SystemExit(1)

    contract = trace.chosen
    arguments = _parse_kv_args(arg_pairs)
    latencies = []
    errors = 0
    for i in range(runs):
        result = runtime.execute(contract, arguments)
        latencies.append(result.latency_ms)
        errors += int(result.is_error)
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


if __name__ == "__main__":
    main()

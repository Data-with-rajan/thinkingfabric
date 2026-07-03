"""Capability Profile — the human-readable "nutrition label" rendering of a
Capability Contract. See WHITEPAPER.md §6."""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

from thinkingfabric.trust import compute_trust


def _inputs_summary(schema: dict) -> str:
    props = schema.get("properties", {}) or {}
    required = set(schema.get("required", []) or [])
    if not props:
        return "—"
    parts = []
    for name, spec in props.items():
        suffix = "" if name in required else " (optional)"
        parts.append(f"{name}: {spec.get('type', 'any')}{suffix}")
    return ", ".join(parts)


def _outputs_summary(schema: dict) -> str:
    props = schema.get("properties", {}) or {}
    if not props:
        return "—"
    parts = [f"{name}: {spec.get('type', 'any')}" for name, spec in props.items()]
    return ", ".join(parts)


def render(contract: dict, history_success_rate: float | None = None) -> Table:
    """Build a Rich Table matching the whitepaper's Capability Profile card."""
    quality = contract.get("quality", {}) or {}
    economics = contract.get("economics", {}) or {}
    trust_block = contract.get("trust", {}) or {}
    breakdown = compute_trust(contract, history_success_rate=history_success_rate)

    cost = economics.get("cost_per_call_usd")
    cost_str = f"${cost:.4f} / call" if cost is not None else economics.get("model", "—")

    lat50 = quality.get("latency_p50_ms")
    lat95 = quality.get("latency_p95_ms")
    latency_str = f"{lat50:.0f}ms p50 / {lat95:.0f}ms p95" if lat50 and lat95 else "—"

    trust_str = f"{breakdown.computed_score:.0f} / 100 (computed"
    if breakdown.declared_score is not None:
        trust_str += f"; {breakdown.declared_score:.0f} declared"
    trust_str += f", {trust_block.get('security_review', 'none')} reviewed)"

    benchmarks = quality.get("benchmarks") or []
    if benchmarks:
        bench_str = "; ".join(f"{b['name']}={b['score']:.1%} (n={b.get('n', '?')})" for b in benchmarks)
    else:
        bench_str = "—"

    table = Table(title=f"Capability Profile — {contract['id']}@{contract['version']}", show_header=False)
    table.add_column("field", style="bold")
    table.add_column("value")

    table.add_row("Capabilities", ", ".join(contract.get("capabilities", [])))
    table.add_row("Cost", cost_str)
    table.add_row("Latency", latency_str)
    table.add_row("Trust", trust_str)
    table.add_row("Inputs", _inputs_summary(contract.get("inputs", {})))
    table.add_row("Outputs", _outputs_summary(contract.get("outputs", {})))
    table.add_row("Benchmarks", bench_str)
    table.add_row("Limitations", "; ".join(contract.get("limitations", [])) or "—")
    table.add_row("Permissions", ", ".join(contract.get("permissions", [])) or "none")
    table.add_row("License", contract.get("license", "—"))
    table.add_row("Lifecycle", contract.get("lifecycle", "—"))

    if breakdown.signature_component == 1.0:
        sig_str = "signed & verified"
    elif breakdown.signature_present:
        sig_str = "[red]signed but INVALID (tampered or wrong key)[/red]"
    else:
        sig_str = "unsigned"
    table.add_row("Signature", sig_str)

    warning = breakdown.divergence_warning()
    if warning:
        table.add_row("[red]Warning[/red]", f"[red]{warning}[/red]")

    return table


def print_profile(contract: dict, console: Console | None = None) -> None:
    console = console or Console()
    console.print(render(contract))

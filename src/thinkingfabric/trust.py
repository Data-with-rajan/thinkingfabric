"""Computed Trust Score.

The whitepaper's Trust Framework principle is "trust is evidence-based, not
popularity" (WHITEPAPER.md §6, §11). A contract's `trust.score` field is a
*declared* number — a publisher can put anything there. This module computes
an independent score from the harder-to-fake evidence a contract carries, so
a declared score can be checked against something.

v0.1 weights (documented, not hidden):
    30% — security review depth
    15% — publisher identity verification
    35% — measured benchmark scores
    20% — runtime execution history

The runtime-history weight currently uses a neutral placeholder (0.8) because
this v0.1 registry does not yet persist execution outcomes across runs — see
ROADMAP.md Phase 2 ("Trust"). That's a real gap, not a rounding error, so it's
called out explicitly wherever a computed score is printed.
"""

from __future__ import annotations

from dataclasses import dataclass

_SECURITY_REVIEW_WEIGHTS = {
    "none": 0.0,
    "self-attested": 0.4,
    "third-party": 0.8,
    "certified": 1.0,
}

_NO_HISTORY_PLACEHOLDER = 0.8

_WEIGHTS = {
    "security": 0.30,
    "verified": 0.15,
    "benchmarks": 0.35,
    "history": 0.20,
}


@dataclass
class TrustBreakdown:
    computed_score: float
    declared_score: float | None
    security_component: float
    verified_component: float
    benchmark_component: float
    history_component: float
    history_is_placeholder: bool

    def divergence_warning(self, threshold: float = 15.0) -> str | None:
        if self.declared_score is None:
            return None
        delta = self.declared_score - self.computed_score
        if delta > threshold:
            return (
                f"declared trust ({self.declared_score:.1f}) is {delta:.1f} points higher "
                f"than computed trust ({self.computed_score:.1f}) — treat the declared score "
                f"with suspicion until independently verified"
            )
        return None


def compute_trust(contract: dict) -> TrustBreakdown:
    trust = contract.get("trust", {}) or {}
    quality = contract.get("quality", {}) or {}

    security_component = _SECURITY_REVIEW_WEIGHTS.get(trust.get("security_review", "none"), 0.0)
    verified_component = 1.0 if trust.get("publisher_verified") else 0.0

    benchmarks = quality.get("benchmarks") or []
    if benchmarks:
        benchmark_component = sum(min(max(b.get("score", 0.0), 0.0), 1.0) for b in benchmarks) / len(benchmarks)
    else:
        benchmark_component = 0.5  # no evidence submitted — neither trusted nor penalized

    history_component = _NO_HISTORY_PLACEHOLDER

    computed = 100 * (
        _WEIGHTS["security"] * security_component
        + _WEIGHTS["verified"] * verified_component
        + _WEIGHTS["benchmarks"] * benchmark_component
        + _WEIGHTS["history"] * history_component
    )

    return TrustBreakdown(
        computed_score=round(computed, 1),
        declared_score=trust.get("score"),
        security_component=security_component,
        verified_component=verified_component,
        benchmark_component=round(benchmark_component, 3),
        history_component=history_component,
        history_is_placeholder=True,
    )

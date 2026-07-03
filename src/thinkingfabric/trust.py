"""Computed Trust Score.

The whitepaper's Trust Framework principle is "trust is evidence-based, not
popularity" (WHITEPAPER.md §6, §11). A contract's `trust.score` field is a
*declared* number — a publisher can put anything there. This module computes
an independent score from the harder-to-fake evidence a contract carries, so
a declared score can be checked against something.

v0.1 weights (documented, not hidden):
    25% — security review depth
    10% — publisher identity verification (self-declared, not cryptographic)
    25% — measured benchmark scores
    15% — runtime execution history (real, once available — see ExecutionHistory)
    25% — cryptographic signature validity (see signing.py)

Signature validity proves integrity (content unchanged since signing) and
that whoever holds the private key produced it — it does NOT prove the
public key belongs to the claimed publisher. Don't conflate the two; see
signing.py's module docstring.
"""

from __future__ import annotations

from dataclasses import dataclass

from thinkingfabric import signing

_SECURITY_REVIEW_WEIGHTS = {
    "none": 0.0,
    "self-attested": 0.4,
    "third-party": 0.8,
    "certified": 1.0,
}

_NO_HISTORY_PLACEHOLDER = 0.8

_WEIGHTS = {
    "security": 0.25,
    "verified": 0.10,
    "benchmarks": 0.25,
    "history": 0.15,
    "signature": 0.25,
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
    signature_component: float
    signature_present: bool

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


def compute_trust(contract: dict, history_success_rate: float | None = None) -> TrustBreakdown:
    """Compute an evidence-based Trust Score.

    `history_success_rate` is an optional real success rate (0.0-1.0) from
    past executions of this exact capability — the caller (typically the CLI,
    via the registry's execution log) supplies it, since trust.py itself has
    no knowledge of registries or execution history. Falls back to a
    documented neutral placeholder if not provided.
    """
    trust = contract.get("trust", {}) or {}
    quality = contract.get("quality", {}) or {}

    security_component = _SECURITY_REVIEW_WEIGHTS.get(trust.get("security_review", "none"), 0.0)
    verified_component = 1.0 if trust.get("publisher_verified") else 0.0

    benchmarks = quality.get("benchmarks") or []
    if benchmarks:
        benchmark_component = sum(min(max(b.get("score", 0.0), 0.0), 1.0) for b in benchmarks) / len(benchmarks)
    else:
        benchmark_component = 0.5  # no evidence submitted — neither trusted nor penalized

    history_is_placeholder = history_success_rate is None
    history_component = _NO_HISTORY_PLACEHOLDER if history_is_placeholder else history_success_rate

    signature_result = signing.verify_contract(contract)
    signature_component = 1.0 if signature_result.valid else 0.0

    computed = 100 * (
        _WEIGHTS["security"] * security_component
        + _WEIGHTS["verified"] * verified_component
        + _WEIGHTS["benchmarks"] * benchmark_component
        + _WEIGHTS["history"] * history_component
        + _WEIGHTS["signature"] * signature_component
    )

    return TrustBreakdown(
        computed_score=round(computed, 1),
        declared_score=trust.get("score"),
        security_component=security_component,
        verified_component=verified_component,
        benchmark_component=round(benchmark_component, 3),
        history_component=round(history_component, 3),
        history_is_placeholder=history_is_placeholder,
        signature_component=signature_component,
        signature_present=bool(contract.get("signature")),
    )

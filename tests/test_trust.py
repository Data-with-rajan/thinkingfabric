from thinkingfabric import signing
from thinkingfabric.trust import compute_trust


def _base_contract(**overrides):
    contract = {
        "id": "trust.test.contract",
        "version": "1.0.0",
        "publisher": "p",
        "purpose": "x",
        "capabilities": ["trust.test.contract"],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
        "trust": {"score": 95, "security_review": "certified", "publisher_verified": True},
        "quality": {"benchmarks": [{"name": "acc", "score": 0.99, "n": 1000}]},
    }
    contract.update(overrides)
    return contract


def test_certified_verified_benchmarked_but_unsigned_cannot_score_near_max():
    """Signature validity is now a real, weighted (25%) trust component —
    an unsigned contract, however good its other signals, should not be
    able to reach a near-maximum computed score."""
    breakdown = compute_trust(_base_contract())
    assert breakdown.computed_score < 80
    assert breakdown.signature_present is False
    assert breakdown.signature_component == 0.0


def test_signing_raises_the_computed_score():
    contract = _base_contract()
    unsigned_score = compute_trust(contract).computed_score

    private_key, _ = signing.generate_keypair()
    signed_contract = signing.sign_contract(contract, private_key)
    signed_breakdown = compute_trust(signed_contract)

    assert signed_breakdown.signature_present is True
    assert signed_breakdown.signature_component == 1.0
    assert signed_breakdown.computed_score > unsigned_score
    assert signed_breakdown.computed_score > 90  # certified + verified + benchmarked + signed


def test_tampering_after_signing_drops_signature_component_to_zero():
    contract = _base_contract()
    private_key, _ = signing.generate_keypair()
    signed_contract = signing.sign_contract(contract, private_key)

    tampered = dict(signed_contract)
    tampered["purpose"] = "a different purpose than what was signed"

    breakdown = compute_trust(tampered)
    assert breakdown.signature_component == 0.0
    assert breakdown.signature_present is True  # a signature block IS present, it's just invalid


def test_unreviewed_unverified_unbenchmarked_scores_lower_than_certified():
    unreviewed = compute_trust({"trust": {}, "quality": {}})
    certified = compute_trust(_base_contract())
    assert unreviewed.computed_score < certified.computed_score
    # security + verification contribute nothing when absent — the only
    # nonzero components left are the neutral benchmark/history placeholders
    assert unreviewed.security_component == 0.0
    assert unreviewed.verified_component == 0.0


def test_inflated_declared_score_triggers_divergence_warning():
    contract = {
        "trust": {"score": 99, "security_review": "none", "publisher_verified": False},
        "quality": {},
    }
    breakdown = compute_trust(contract)
    warning = breakdown.divergence_warning()
    assert warning is not None
    assert "declared trust" in warning


def test_missing_trust_and_quality_blocks_dont_crash():
    breakdown = compute_trust({})
    assert 0 <= breakdown.computed_score <= 100
    assert breakdown.declared_score is None


def test_history_success_rate_overrides_placeholder():
    contract = {"trust": {}, "quality": {}}
    placeholder_breakdown = compute_trust(contract)
    assert placeholder_breakdown.history_is_placeholder is True

    real_history_breakdown = compute_trust(contract, history_success_rate=0.2)
    assert real_history_breakdown.history_is_placeholder is False
    assert real_history_breakdown.history_component == 0.2
    # a documented-bad real history rate should score lower than the neutral placeholder
    assert real_history_breakdown.computed_score < placeholder_breakdown.computed_score

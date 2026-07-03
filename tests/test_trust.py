from thinkingfabric.trust import compute_trust


def test_certified_verified_benchmarked_scores_high():
    contract = {
        "trust": {"score": 95, "security_review": "certified", "publisher_verified": True},
        "quality": {"benchmarks": [{"name": "acc", "score": 0.99, "n": 1000}]},
    }
    breakdown = compute_trust(contract)
    assert breakdown.computed_score > 90
    assert breakdown.divergence_warning() is None


def test_unreviewed_unverified_unbenchmarked_scores_lower_than_certified():
    unreviewed = compute_trust({"trust": {}, "quality": {}})
    certified = compute_trust(
        {
            "trust": {"security_review": "certified", "publisher_verified": True},
            "quality": {"benchmarks": [{"name": "acc", "score": 0.99, "n": 1000}]},
        }
    )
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

from thinkingfabric import history


def test_no_history_returns_none(tmp_path):
    assert history.success_rate("nothing.recorded", "1.0.0", registry_dir=tmp_path) is None


def test_success_rate_computed_from_recorded_executions(tmp_path):
    history.record_execution("a.b", "1.0.0", success=True, latency_ms=10.0, registry_dir=tmp_path)
    history.record_execution("a.b", "1.0.0", success=True, latency_ms=12.0, registry_dir=tmp_path)
    history.record_execution("a.b", "1.0.0", success=False, latency_ms=15.0, registry_dir=tmp_path)
    history.record_execution("a.b", "1.0.0", success=True, latency_ms=11.0, registry_dir=tmp_path)

    rate = history.success_rate("a.b", "1.0.0", registry_dir=tmp_path)
    assert rate == 0.75


def test_success_rate_only_counts_matching_id_and_version(tmp_path):
    history.record_execution("a.b", "1.0.0", success=True, latency_ms=10.0, registry_dir=tmp_path)
    history.record_execution("a.b", "2.0.0", success=False, latency_ms=10.0, registry_dir=tmp_path)  # different version
    history.record_execution("c.d", "1.0.0", success=False, latency_ms=10.0, registry_dir=tmp_path)  # different id

    rate = history.success_rate("a.b", "1.0.0", registry_dir=tmp_path)
    assert rate == 1.0


def test_success_rate_uses_only_the_recent_window(tmp_path):
    for _ in range(5):
        history.record_execution("a.b", "1.0.0", success=False, latency_ms=10.0, registry_dir=tmp_path)
    for _ in range(3):
        history.record_execution("a.b", "1.0.0", success=True, latency_ms=10.0, registry_dir=tmp_path)

    # window of 3 should only see the 3 most recent (all successes)
    assert history.success_rate("a.b", "1.0.0", registry_dir=tmp_path, window=3) == 1.0
    # full window sees all 8
    assert history.success_rate("a.b", "1.0.0", registry_dir=tmp_path, window=50) == 3 / 8


def test_tolerates_corrupted_trailing_line(tmp_path):
    history.record_execution("a.b", "1.0.0", success=True, latency_ms=10.0, registry_dir=tmp_path)
    log_path = tmp_path / history._LOG_FILENAME
    with log_path.open("a", encoding="utf-8") as f:
        f.write('{"capability_id": "a.b", incomplete')

    rate = history.success_rate("a.b", "1.0.0", registry_dir=tmp_path)
    assert rate == 1.0

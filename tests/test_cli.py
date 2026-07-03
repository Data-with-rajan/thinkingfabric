from click.testing import CliRunner

from thinkingfabric.cli import main


def _run(args, env=None):
    runner = CliRunner()
    return runner.invoke(main, args, env=env)


def test_validate_success(github_example_path):
    result = _run(["validate", str(github_example_path)])
    assert result.exit_code == 0
    assert "VALID" in result.output


def test_validate_failure(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: BAD ID\nversion: x\n")
    result = _run(["validate", str(bad)])
    assert result.exit_code == 1
    assert "does not match" in result.output  # regex message must survive markup escaping intact
    assert "[a-z0-9]" in result.output


def test_inspect_renders_profile(github_example_path):
    result = _run(["inspect", str(github_example_path)])
    assert result.exit_code == 0
    assert "Capability Profile" in result.output
    assert "github.search.code" in result.output


def test_publish_then_list(github_example_path, registry_dir):
    publish_result = _run(["publish", str(github_example_path), "--registry-dir", str(registry_dir)])
    assert publish_result.exit_code == 0

    list_result = _run(["list", "--registry-dir", str(registry_dir)])
    assert list_result.exit_code == 0
    assert "github.search.code" in list_result.output


def test_search_no_match(registry_dir):
    result = _run(["search", "nothing.here", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 0
    assert "no capability matching" in result.output


def test_search_with_match_renders_profile(populated_registry):
    """The only prior `search` test was the no-match branch — this one was
    never actually exercised, found via a coverage check."""
    result = _run(["search", "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "Capability Profile" in result.output
    assert "time.convert" in result.output


def test_list_empty_registry_shows_message(registry_dir):
    result = _run(["list", "--registry-dir", str(registry_dir)])
    assert result.exit_code == 0
    assert "empty registry" in result.output


def test_plan_success_without_json_prints_reason(populated_registry):
    """test_plan_json_output only covers the --json branch — the plain-text
    success branch (the green "selected ..." line) was never hit before."""
    result = _run(["plan", "time.convert", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    assert "selected time.convert" in result.output


def test_plan_json_output(populated_registry):
    result = _run(["plan", "time.convert", "--json", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 0
    import json

    data = json.loads(result.output)
    assert data["chosen"]["id"] == "time.convert"


def test_plan_unreachable_min_trust_exits_nonzero(populated_registry):
    result = _run(["plan", "time.convert", "--min-trust", "999", "--registry-dir", str(populated_registry)])
    assert result.exit_code == 1


def test_run_executes_real_capability_end_to_end(populated_registry):
    result = _run([
        "run", "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "result" in result.output


def test_benchmark_reports_measured_vs_declared(populated_registry):
    result = _run([
        "benchmark", "time.convert",
        "--arg", "source_timezone=UTC",
        "--arg", "time=09:00",
        "--arg", "target_timezone=UTC",
        "--runs", "2",
        "--registry-dir", str(populated_registry),
    ])
    assert result.exit_code == 0
    assert "measured" in result.output
    assert "declared" in result.output

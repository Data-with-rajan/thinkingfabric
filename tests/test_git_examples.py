"""git-status.capability.yaml / git-log.capability.yaml: real execution
against this repo's own .git directory. REPO_ROOT (not a hardcoded absolute
path) is what makes this portable across every CI runner — the checked-out
repo is a real git working tree wherever it lands."""

from pathlib import Path

from thinkingfabric import runtime
from thinkingfabric.contract import load_and_validate

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_git_status_contract_is_valid(git_status_example_path):
    load_and_validate(git_status_example_path)  # should not raise


def test_git_log_contract_is_valid(git_log_example_path):
    load_and_validate(git_log_example_path)  # should not raise


def test_git_status_executes_for_real_against_this_repo(git_status_example_path):
    contract = load_and_validate(git_status_example_path)
    result = runtime.execute(contract, {"repo_path": str(REPO_ROOT)})
    assert not result.is_error
    assert "branch" in result.output.lower()


def test_git_log_executes_for_real_against_this_repo(git_log_example_path):
    contract = load_and_validate(git_log_example_path)
    result = runtime.execute(contract, {"repo_path": str(REPO_ROOT), "max_count": 2})
    assert not result.is_error
    assert "commit" in result.output.lower()


def test_git_registry_fixture_publishes_both(git_registry):
    from thinkingfabric import registry

    ids = {c["id"] for c in registry.list_all(git_registry)}
    assert ids == {"git.status", "git.log"}


def test_plan_rejects_git_status_without_filesystem_permission(git_registry):
    from thinkingfabric import planner

    trace = planner.plan("git.status", git_registry)
    assert trace.chosen is None
    assert "filesystem" in trace.candidates[0].rejection_reason


def test_run_git_status_end_to_end_through_cli(git_registry):
    from click.testing import CliRunner

    from thinkingfabric.cli import main

    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "run", "git.status",
            "--arg", f"repo_path={REPO_ROOT}",
            "--allow-permission", "filesystem",
            "--registry-dir", str(git_registry),
        ],
    )
    assert result.exit_code == 0
    assert "result" in result.output

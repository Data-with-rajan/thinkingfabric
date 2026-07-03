import pytest

from thinkingfabric.contract import contract_key, load_and_validate, load_contract_file
from thinkingfabric.schema import ContractValidationError


def test_load_and_validate_github_example(github_example_path):
    contract = load_and_validate(github_example_path)
    assert contract["id"] == "github.search.code"
    assert contract["wraps"]["protocol"] == "mcp"
    assert contract["wraps"]["tool_name"] == "search_code"


def test_load_and_validate_time_example(time_example_path):
    contract = load_and_validate(time_example_path)
    assert contract["id"] == "time.convert"
    assert contract["wraps"]["launch"]["command"] == "python"


def test_contract_key():
    assert contract_key({"id": "a.b", "version": "1.2.3"}) == "a.b@1.2.3"


def test_load_and_validate_rejects_invalid(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: BAD ID\nversion: x\n")
    with pytest.raises(ContractValidationError):
        load_and_validate(bad)


def test_load_contract_file_rejects_unknown_extension(tmp_path):
    bad = tmp_path / "contract.txt"
    bad.write_text("id: a.b\n")
    with pytest.raises(ValueError):
        load_contract_file(bad)

import json
from pathlib import Path

import pytest

from thinkingfabric.schema import ContractValidationError, load_schema, validate

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_bundled_schema_matches_spec_source_of_truth():
    """The package ships its own copy of the schema (so pip installs work
    outside this monorepo) — this test is the guard that keeps it from
    silently drifting from SPEC/capability.schema.json, the canonical source."""
    spec_path = REPO_ROOT / "SPEC" / "capability.schema.json"
    assert json.loads(spec_path.read_text()) == load_schema()


def test_valid_contract_passes(github_example_path):
    import yaml

    contract = yaml.safe_load(github_example_path.read_text())
    validate(contract)  # should not raise


def test_missing_required_fields_rejected():
    with pytest.raises(ContractValidationError) as exc_info:
        validate({"id": "x.y", "version": "1.0.0"})
    errors = "\n".join(exc_info.value.errors)
    assert "publisher" in errors
    assert "capabilities" in errors


@pytest.mark.parametrize(
    "bad_id",
    ["BAD ID", "Has-Caps", "trailing.", ".leading", "with space"],
)
def test_id_pattern_rejects_invalid_ids(bad_id):
    contract = {
        "id": bad_id,
        "version": "1.0.0",
        "publisher": "p",
        "purpose": "x",
        "capabilities": [bad_id],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
    }
    with pytest.raises(ContractValidationError):
        validate(contract)


def test_id_pattern_accepts_hierarchical_ids():
    contract = {
        "id": "github.search.code",
        "version": "1.0.0",
        "publisher": "p",
        "purpose": "x",
        "capabilities": ["github.search.code"],
        "inputs": {"type": "object"},
        "outputs": {"type": "object"},
    }
    validate(contract)  # should not raise

"""Loading Capability Contract files (YAML or JSON) from disk."""

from __future__ import annotations

import json
from pathlib import Path

from thinkingfabric import _yaml
from thinkingfabric.schema import validate


def load_contract_file(path: str | Path) -> dict:
    """Parse a .yaml/.yml/.json Capability Contract file into a dict. Does not validate —
    call `validate_contract_file` or `thinkingfabric.schema.validate` for that."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        data = _yaml.load(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    else:
        raise ValueError(f"Unrecognized contract file extension: {path.suffix} (expected .yaml/.yml/.json)")
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a JSON/YAML object")
    return data


def load_and_validate(path: str | Path) -> dict:
    """Load a contract file and validate it against the schema, raising
    ContractValidationError on failure."""
    contract = load_contract_file(path)
    validate(contract)
    return contract


def contract_key(contract: dict) -> str:
    """The registry storage key for a contract: `id@version`."""
    return f"{contract['id']}@{contract['version']}"

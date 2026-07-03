"""Loading and validating Capability Contracts against the bundled JSON Schema."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

import jsonschema


class ContractValidationError(Exception):
    """Raised when a contract fails schema validation. Carries every error found,
    not just the first, so a user can fix a contract in one pass."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


@lru_cache(maxsize=1)
def load_schema() -> dict:
    raw = resources.files("thinkingfabric.schemas").joinpath("capability.schema.json").read_text()
    return json.loads(raw)


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    """Built once and reused — constructing a fresh validator per call showed
    up as real, measurable overhead when validating thousands of contracts
    during stress testing."""
    schema = load_schema()
    return jsonschema.validators.validator_for(schema)(schema)


def validate(contract: dict) -> None:
    """Validate a contract dict against the Capability Contract schema.

    Raises ContractValidationError with every violation found, rather than
    stopping at the first one.
    """
    errors = sorted(_validator().iter_errors(contract), key=lambda e: list(e.path))
    if errors:
        messages = []
        for e in errors:
            location = "/".join(str(p) for p in e.path) or "<root>"
            messages.append(f"{location}: {e.message}")
        raise ContractValidationError(messages)

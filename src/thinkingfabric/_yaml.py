"""Fast YAML loading shared by contract.py and registry.py.

PyYAML's pure-Python SafeLoader is ~10x slower than the C-based CSafeLoader
(libyaml) — measured directly while stress-testing the registry at 2,000
contracts: list_all() dropped from ~12.6s to sub-second after this change.
Falls back to the pure-Python loader if libyaml isn't installed in a given
environment, since that's an optional PyYAML dependency, not guaranteed.
"""

from __future__ import annotations

import yaml

FastLoader = yaml.CSafeLoader if getattr(yaml, "__with_libyaml__", False) else yaml.SafeLoader


def load(text: str):
    return yaml.load(text, Loader=FastLoader)

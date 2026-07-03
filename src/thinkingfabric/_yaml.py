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

# Both candidates are "Safe" loader variants — neither can construct arbitrary
# Python objects (no `!!python/object/apply:...` etc.), unlike yaml.Loader /
# yaml.UnsafeLoader / yaml.FullLoader. This check is deliberate defense in
# depth: if a future edit ever swaps FastLoader for an unsafe one, fail loudly
# at import time instead of silently reintroducing arbitrary code execution
# via a malicious contract file. A plain `assert` would be wrong here — it's
# stripped entirely under `python -O`, silently removing exactly the
# protection this exists for — so this raises unconditionally instead.
#
# The check itself must be against SafeConstructor, not SafeLoader: PyYAML's
# CSafeLoader and SafeLoader are SIBLING classes (CSafeLoader inherits from
# CParser + SafeConstructor; SafeLoader inherits from Reader/Scanner/Parser/
# Composer + SafeConstructor) — CSafeLoader is NOT a subclass of SafeLoader.
# The first version of this check used `issubclass(FastLoader, SafeLoader)`,
# which is False for CSafeLoader and made the whole package fail to import.
# SafeConstructor is the actual class both derive their "safe" behavior from.
if not issubclass(FastLoader, yaml.constructor.SafeConstructor):
    raise RuntimeError(f"{FastLoader!r} is not a safe YAML loader — refusing to load untrusted contract files with it")


def load(text: str):
    return yaml.load(text, Loader=FastLoader)  # nosec B506 -- FastLoader is always Safe, asserted above

"""Registry (WHITEPAPER.md §6 / §14).

`RegistryBackend` is the abstraction the Planner and CLI actually depend on
(Dependency Inversion) — `LocalFileRegistry` is Phase 1's one implementation.
Federation across independent registries (the Intelligence Fabric, Phase 2+)
means writing another `RegistryBackend` (e.g. a remote/HTTP-backed one)
without touching Planner or CLI code (Open/Closed): they only ever call
through the interface.

`_ContractIndex` is a separate concern from `LocalFileRegistry` (Single
Responsibility): it only knows how to persist/reconcile the on-disk index,
not how to publish, search, or match capabilities. Two designs were tried and
measured under stress testing at 2,000 published contracts before landing on
the append-only log this class implements:

  1. Re-parsing every YAML file on every list_all()/search() call: correct,
     but several seconds per call — mostly per-file I/O overhead, not YAML
     parsing (Windows especially; likely antivirus scanning newly-touched
     files, not something this code can control).
  2. A single JSON index file, rewritten in full on every publish(): fixed
     list_all()/search() (now sub-100ms) but made bulk publishing itself
     O(n^2) — rewriting a file that's grown to hold 2,000 entries 2,000
     times over.

The individual `*.yaml` files remain the source of truth (human-editable, one
contract each); `_index.jsonl` is a derived, self-healing cache next to them —
if it's missing, stale, or a file was added/edited/removed outside of
publish(), `_ContractIndex` detects the drift and reconciles automatically
rather than serving wrong data.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Protocol, runtime_checkable

import yaml

from thinkingfabric import _yaml
from thinkingfabric.contract import contract_key, load_and_validate
from thinkingfabric.schema import validate

DEFAULT_REGISTRY_DIR = Path.home() / ".thinkingfabric" / "registry"


def _matches(query: str, capability_id: str) -> bool:
    """Hierarchical prefix match: a query of `github.search` matches
    `github.search.code`, and an exact query matches itself — this is the
    dot-hierarchy semantics described for the Capability Graph."""
    return capability_id == query or capability_id.startswith(query + ".")


class _ContractIndex:
    """Owns the on-disk `_index.jsonl` cache for one registry directory:
    appending entries and reconciling drift. Knows nothing about publishing,
    searching, or capability matching — that's `LocalFileRegistry`'s job."""

    FILENAME = "_index.jsonl"

    def __init__(self, registry_dir: Path):
        self._dir = registry_dir
        self._path = registry_dir / self.FILENAME

    def append(self, filename: str, mtime: float, contract: dict) -> None:
        line = json.dumps({"filename": filename, "mtime": mtime, "contract": contract})
        with self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def _files_on_disk(self) -> dict[str, float]:
        return {p.name: p.stat().st_mtime for p in self._dir.glob("*.yaml")}

    def _replay(self) -> dict[str, dict]:
        """filename -> {"mtime": ..., "contract": ...}; later lines for the
        same filename win, so a re-publish just needs another append, not a
        rewrite."""
        if not self._path.exists():
            return {}
        entries: dict[str, dict] = {}
        try:
            with self._path.open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # tolerate a torn last line from an interrupted append
                    entries[row["filename"]] = {"mtime": row["mtime"], "contract": row["contract"]}
        except OSError:
            return {}
        return entries

    def _compact(self, entries: dict[str, dict]) -> None:
        """Collapse the log to one line per filename — only done when
        reconciling drift, not on the normal append-only publish path."""
        lines = [json.dumps({"filename": name, **entry}) for name, entry in entries.items()]
        text = "\n".join(lines) + ("\n" if lines else "")
        self._path.write_text(text, encoding="utf-8")

    def current_entries(self) -> dict[str, dict]:
        """The reconciled, up-to-date filename -> {mtime, contract} view,
        self-healing if the log is missing, stale, or drifted from disk."""
        on_disk = self._files_on_disk()
        indexed = self._replay()

        missing_or_stale = [
            name for name, mtime in on_disk.items()
            if name not in indexed or abs(indexed[name]["mtime"] - mtime) > 1e-6
        ]
        deleted = set(indexed) - set(on_disk)

        if missing_or_stale or deleted:
            for name in missing_or_stale:
                contract = _yaml.load((self._dir / name).read_text(encoding="utf-8"))
                indexed[name] = {"mtime": on_disk[name], "contract": contract}
            for name in deleted:
                del indexed[name]
            self._compact(indexed)

        return indexed


@runtime_checkable
class RegistryBackend(Protocol):
    """What the Planner and CLI actually depend on — a structural interface,
    not a concrete directory-of-YAML-files implementation. Phase 2's
    federated/remote registries (WHITEPAPER.md §6, "Intelligence Fabric")
    are meant to satisfy this same shape."""

    def publish(self, contract_path: str | Path) -> Path | str: ...
    def list_all(self) -> list[dict]: ...
    def search(self, query: str) -> list[dict]: ...
    def get(self, capability_id: str, version: str | None = None) -> dict | None: ...

    # publish()'s return type is Path | str, not just Path: LocalFileRegistry
    # copies a real file and can point back to it; registry_remote.RemoteRegistry
    # has no local file to point to once a contract has been POSTed to a
    # server, so it returns the id@version key as a plain string instead.


class LocalFileRegistry:
    """Phase 1's one local `RegistryBackend`: a directory of `*.yaml`
    contract files plus a self-healing index (`_ContractIndex`). Also used
    server-side by `registry_server.RegistryServer` — the Intelligence
    Fabric's first slice (see that module) is a thin HTTP facade in front
    of exactly this same class, not a different storage mechanism."""

    def __init__(self, registry_dir: Path = DEFAULT_REGISTRY_DIR):
        self.registry_dir = registry_dir

    def _index_new_entry(self, dest: Path, contract: dict) -> None:
        index = _ContractIndex(self.registry_dir)
        index.append(dest.name, dest.stat().st_mtime, contract)

    def publish(self, contract_path: str | Path) -> Path:
        """Validate a contract file, copy it into the registry keyed by
        id@version, and append an index entry — O(1), not a full rewrite."""
        contract = load_and_validate(contract_path)
        self.registry_dir.mkdir(parents=True, exist_ok=True)
        dest = self.registry_dir / f"{contract_key(contract)}.yaml"
        shutil.copy(str(contract_path), str(dest))
        self._index_new_entry(dest, contract)
        return dest

    def publish_contract(self, contract: dict) -> Path:
        """Like publish(), but for an already-parsed dict rather than a file
        path — there's no original file to copy byte-for-byte once a
        contract has arrived as a JSON body over HTTP (registry_server.py),
        so it's re-serialized to YAML instead. Still validated here too
        (defense in depth: a server shouldn't trust that a client actually
        ran load_and_validate before sending it)."""
        validate(contract)
        self.registry_dir.mkdir(parents=True, exist_ok=True)
        dest = self.registry_dir / f"{contract_key(contract)}.yaml"
        dest.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")
        self._index_new_entry(dest, contract)
        return dest

    def list_all(self) -> list[dict]:
        if not self.registry_dir.exists():
            return []
        entries = _ContractIndex(self.registry_dir).current_entries()
        return [entry["contract"] for _, entry in sorted(entries.items())]

    def search(self, query: str) -> list[dict]:
        """Every published contract with at least one capability id matching
        the query under dot-hierarchy semantics."""
        return [
            c for c in self.list_all()
            if any(_matches(query, cap) for cap in c.get("capabilities", []))
        ]

    def get(self, capability_id: str, version: str | None = None) -> dict | None:
        """One exact contract by id (and optionally version — latest by
        version-string sort if omitted)."""
        matches = [c for c in self.list_all() if c.get("id") == capability_id]
        if version is not None:
            matches = [c for c in matches if c.get("version") == version]
        if not matches:
            return None
        matches.sort(key=lambda c: c.get("version", ""))
        return matches[-1]


# Module-level functional API — thin wrappers over LocalFileRegistry, kept so
# existing CLI/Planner/test call sites don't need to change. Anything that
# wants to depend on the abstraction instead (e.g. a future remote registry)
# should construct and pass a RegistryBackend directly rather than use these.


def publish(contract_path: str | Path, registry_dir: Path = DEFAULT_REGISTRY_DIR) -> Path:
    return LocalFileRegistry(registry_dir).publish(contract_path)


def list_all(registry_dir: Path = DEFAULT_REGISTRY_DIR) -> list[dict]:
    return LocalFileRegistry(registry_dir).list_all()


def search(query: str, registry_dir: Path = DEFAULT_REGISTRY_DIR) -> list[dict]:
    return LocalFileRegistry(registry_dir).search(query)


def get(capability_id: str, version: str | None = None, registry_dir: Path = DEFAULT_REGISTRY_DIR) -> dict | None:
    return LocalFileRegistry(registry_dir).get(capability_id, version)

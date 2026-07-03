"""Local, file-based Registry (WHITEPAPER.md §6 / §14).

Phase 1 scope is deliberately a local directory of contract files, not a
networked service — see ROADMAP.md. Federation across independent registries
(the Intelligence Fabric) is a Phase 2+ concern.

The individual `*.yaml` files are the source of truth (human-editable, one
contract each). `_index.jsonl` is a derived, self-healing append-only cache
next to them. Two designs were tried and measured under stress testing at
2,000 published contracts before landing here:

  1. Re-parsing every YAML file on every list_all()/search() call: correct,
     but several seconds per call — mostly per-file I/O overhead, not YAML
     parsing (Windows especially; likely antivirus scanning newly-touched
     files, not something this code can control).
  2. A single JSON index file, rewritten in full on every publish(): fixed
     list_all()/search() (now sub-100ms) but made bulk publishing itself
     O(n^2) — rewriting a file that's grown to hold 2,000 entries 2,000
     times over.

This version appends one line per publish() (O(1)) and replays the log on
read, reconciling against what's actually on disk so a missing/extra/edited
file still gets picked up correctly rather than silently serving stale data.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from thinkingfabric import _yaml
from thinkingfabric.contract import contract_key, load_and_validate

DEFAULT_REGISTRY_DIR = Path.home() / ".thinkingfabric" / "registry"

_INDEX_FILENAME = "_index.jsonl"


def _matches(query: str, capability_id: str) -> bool:
    """Hierarchical prefix match: a query of `github.search` matches
    `github.search.code`, and an exact query matches itself — this is the
    dot-hierarchy semantics described for the Capability Graph."""
    return capability_id == query or capability_id.startswith(query + ".")


def _files_on_disk(registry_dir: Path) -> dict[str, float]:
    return {p.name: p.stat().st_mtime for p in registry_dir.glob("*.yaml")}


def _append_index_entry(registry_dir: Path, filename: str, mtime: float, contract: dict) -> None:
    line = json.dumps({"filename": filename, "mtime": mtime, "contract": contract})
    with (registry_dir / _INDEX_FILENAME).open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _replay_index(registry_dir: Path) -> dict[str, dict]:
    """filename -> {"mtime": ..., "contract": ...}; later lines for the same
    filename win, so a re-publish just needs another append, not a rewrite."""
    index_path = registry_dir / _INDEX_FILENAME
    if not index_path.exists():
        return {}
    entries: dict[str, dict] = {}
    try:
        with index_path.open(encoding="utf-8") as f:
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


def _rewrite_index_compact(registry_dir: Path, entries: dict[str, dict]) -> None:
    """Collapse the log to one line per filename — only done when reconciling
    drift (a file added/removed/edited outside of publish()), not on the
    normal publish path."""
    lines = [json.dumps({"filename": name, **entry}) for name, entry in entries.items()]
    text = "\n".join(lines) + ("\n" if lines else "")
    (registry_dir / _INDEX_FILENAME).write_text(text, encoding="utf-8")


def _load_all_with_index(registry_dir: Path) -> dict[str, dict]:
    on_disk = _files_on_disk(registry_dir)
    indexed = _replay_index(registry_dir)

    missing_or_stale = [
        name for name, mtime in on_disk.items()
        if name not in indexed or abs(indexed[name]["mtime"] - mtime) > 1e-6
    ]
    deleted = set(indexed) - set(on_disk)

    if missing_or_stale or deleted:
        for name in missing_or_stale:
            contract = _yaml.load((registry_dir / name).read_text(encoding="utf-8"))
            indexed[name] = {"mtime": on_disk[name], "contract": contract}
        for name in deleted:
            del indexed[name]
        _rewrite_index_compact(registry_dir, indexed)

    return indexed


def publish(contract_path: str | Path, registry_dir: Path = DEFAULT_REGISTRY_DIR) -> Path:
    """Validate a contract file, copy it into the registry keyed by id@version,
    and append an index entry — O(1), not a full index rewrite."""
    contract = load_and_validate(contract_path)
    registry_dir.mkdir(parents=True, exist_ok=True)
    dest = registry_dir / f"{contract_key(contract)}.yaml"
    shutil.copy(str(contract_path), str(dest))
    _append_index_entry(registry_dir, dest.name, dest.stat().st_mtime, contract)
    return dest


def list_all(registry_dir: Path = DEFAULT_REGISTRY_DIR) -> list[dict]:
    if not registry_dir.exists():
        return []
    index = _load_all_with_index(registry_dir)
    return [entry["contract"] for _, entry in sorted(index.items())]


def search(query: str, registry_dir: Path = DEFAULT_REGISTRY_DIR) -> list[dict]:
    """Return every published contract with at least one capability id matching
    the query under dot-hierarchy semantics."""
    return [
        c for c in list_all(registry_dir)
        if any(_matches(query, cap) for cap in c.get("capabilities", []))
    ]


def get(capability_id: str, version: str | None = None, registry_dir: Path = DEFAULT_REGISTRY_DIR) -> dict | None:
    """Fetch one exact contract by id (and optionally version — latest by
    filename sort order if omitted)."""
    matches = [c for c in list_all(registry_dir) if c.get("id") == capability_id]
    if version is not None:
        matches = [c for c in matches if c.get("version") == version]
    if not matches:
        return None
    matches.sort(key=lambda c: c.get("version", ""))
    return matches[-1]

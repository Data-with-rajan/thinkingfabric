"""Execution History — real, persisted outcomes feeding the Trust Score's
runtime-history component (WHITEPAPER.md §6/§11), replacing the neutral
placeholder `trust.py` used until this existed.

Same append-only-log pattern as `registry._ContractIndex`: writes are O(1)
appends, reads happen only when a success rate is actually needed. Kept as
its own module rather than folded into `registry.py` — recording/reading
executions is a different responsibility from publishing/searching contracts
(Single Responsibility), even though both live next to the same directory.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from thinkingfabric.registry import DEFAULT_REGISTRY_DIR

_LOG_FILENAME = "_execution_log.jsonl"


def record_execution(
    capability_id: str,
    version: str,
    success: bool,
    latency_ms: float,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
) -> None:
    registry_dir.mkdir(parents=True, exist_ok=True)
    entry = {
        "capability_id": capability_id,
        "version": version,
        "success": success,
        "latency_ms": latency_ms,
        "recorded_at": time.time(),
    }
    with (registry_dir / _LOG_FILENAME).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def success_rate(
    capability_id: str,
    version: str,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    window: int = 50,
) -> float | None:
    """Real success rate over the last `window` recorded executions of this
    exact capability@version. Returns None if there's no history yet — the
    caller (trust.compute_trust) falls back to its documented neutral
    placeholder in that case, rather than treating "no data" as "0% success."
    """
    log_path = registry_dir / _LOG_FILENAME
    if not log_path.exists():
        return None

    matches = []
    try:
        with log_path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue  # tolerate a torn last line from an interrupted append
                if entry.get("capability_id") == capability_id and entry.get("version") == version:
                    matches.append(entry)
    except OSError:
        return None

    if not matches:
        return None

    recent = matches[-window:]
    return sum(1 for e in recent if e.get("success")) / len(recent)

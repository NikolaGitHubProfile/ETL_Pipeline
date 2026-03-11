"""Pipeline state persistence — reads/writes data/pipeline_state.json.

Thread-safe: all reads/writes are protected by a module-level lock so that
concurrent supplier threads can safely update state without races.

Used by:
  - Schedule filtering (Point 1): skip suppliers whose interval has not elapsed
  - Alert suppression (Point 3): throttle repeated developer alert emails
  - Commercial digest tracking (Point 4): record when last digest was sent
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

STATE_FILE = Path("data/pipeline_state.json")
_LOCK = threading.Lock()


def _load() -> dict[str, Any]:
    """Load state file. Returns {} if missing or corrupt."""
    if not STATE_FILE.exists():
        return {}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("state_load_failed", error=str(exc))
        return {}


def _save(state: dict[str, Any]) -> None:
    """Atomically save state file (temp → rename)."""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_name(STATE_FILE.stem + ".tmp.json")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False, default=str)
        os.replace(tmp, STATE_FILE)
    except OSError as exc:
        logger.error("state_save_failed", error=str(exc))


def get_supplier_state(supplier: str) -> dict[str, Any]:
    """Return a copy of the state entry for one supplier (empty dict if absent)."""
    with _LOCK:
        return dict(_load().get(supplier, {}))


def update_supplier_state(supplier: str, updates: dict[str, Any]) -> None:
    """Merge *updates* into the state entry for *supplier*, then save."""
    with _LOCK:
        state = _load()
        entry = state.setdefault(supplier, {})
        entry.update(updates)
        _save(state)


def load_all() -> dict[str, Any]:
    """Return a snapshot of the entire state file."""
    with _LOCK:
        return dict(_load())

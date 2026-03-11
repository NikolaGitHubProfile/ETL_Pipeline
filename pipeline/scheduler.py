"""Schedule filtering for the ETL pipeline.

Determines which suppliers are due for a run based on their configured schedule
interval and the last successful run timestamp stored in the state file.

Extracted from main.py so this logic can be imported without the CLI entry point.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from pipeline.registry import load_config
from pipeline.state import get_supplier_state

_SCHEDULE_HOURS: dict[str, float] = {
    "always": 0,
    "every_1h": 1,
    "every_2h": 2,
    "every_4h": 4,
    "every_6h": 6,
    "every_8h": 8,
    "every_12h": 12,
    "every_24h": 24,
    "daily": 24,
    "weekly": 168,
}


def _get_schedule(supplier: str, config_path: Path) -> str:
    """Return the schedule string for a supplier (default "always").

    Args:
        supplier: Supplier identifier.
        config_path: Path to the supplier YAML.

    Returns:
        Schedule string (e.g. "every_6h", "daily", "always").
    """
    try:
        cfg = load_config(supplier, config_path=config_path)
        return str(cfg.get("pipeline", {}).get("schedule", "always"))
    except Exception:  # noqa: BLE001
        return "always"


def _should_run(supplier: str, schedule: str) -> bool:
    """Return True if this supplier is due for a run based on its schedule.

    Logic:
    - "always": always True
    - "every_Nh" / "daily" / "weekly": True when last_success is older than N hours
    - Any supplier with status == "failed" in state file: always True (auto-retry)

    Args:
        supplier: Supplier identifier.
        schedule: Schedule string from YAML.

    Returns:
        True if the supplier should run, False if its interval has not elapsed.
    """
    if schedule == "always":
        return True

    state = get_supplier_state(supplier)

    # Always retry failed suppliers regardless of schedule interval
    if state.get("status") == "failed":
        return True

    interval_hours = _SCHEDULE_HOURS.get(schedule, 0)
    if interval_hours <= 0:
        return True

    last_success_str = state.get("last_success")
    if not last_success_str:
        return True  # Never ran successfully → run now

    try:
        last_dt = datetime.fromisoformat(last_success_str)
        elapsed = datetime.now() - last_dt
        return elapsed >= timedelta(hours=interval_hours)
    except ValueError:
        return True


def _filter_by_schedule(
    entries: list[tuple[str, str, Path]],
    ignore_schedule: bool,
) -> tuple[list[tuple[str, str, Path]], list[str]]:
    """Filter entries by schedule, returning (to_run, skipped_names).

    Args:
        entries: List of (country, supplier, config_path) tuples.
        ignore_schedule: When True, always return all entries (no filtering).

    Returns:
        Tuple of (entries_to_run, list_of_skipped_supplier_names).
    """
    if ignore_schedule:
        return entries, []

    to_run = []
    skipped = []
    for country, supplier, config_path in entries:
        schedule = _get_schedule(supplier, config_path)
        if _should_run(supplier, schedule):
            to_run.append((country, supplier, config_path))
        else:
            skipped.append(supplier)

    return to_run, skipped

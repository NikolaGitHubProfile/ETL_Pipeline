"""Supplier registry — config discovery and adapter instantiation.

Extracted from main.py so the web app and other callers can import these
without pulling in the CLI entry point.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path("configs/suppliers")


def load_config(supplier: str, config_path: Path | None = None) -> dict[str, Any]:
    """Load and return the YAML config for a supplier.

    Args:
        supplier: Supplier identifier (e.g. "msan").
        config_path: Direct path to the YAML file.  When omitted the function
            searches recursively under CONFIG_DIR for ``<supplier>.yaml``.

    Returns:
        Parsed YAML as a dict.

    Raises:
        FileNotFoundError: If no config file exists for the supplier.
    """
    if config_path is None:
        matches = list(CONFIG_DIR.rglob(f"{supplier}.yaml"))
        if not matches:
            raise FileNotFoundError(f"No config found for supplier '{supplier}'")
        config_path = matches[0]
    with open(config_path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _read_priority(config_path: Path) -> int:
    """Read the ``pipeline.priority`` field from a supplier YAML.

    Returns 50 (the default) when the field is absent or the file cannot be
    parsed.  This is intentionally lenient so a malformed YAML does not break
    discovery of all other suppliers.

    Args:
        config_path: Path to a supplier YAML file.

    Returns:
        Integer priority in the range 1–100 (default 50).
    """
    try:
        with open(config_path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        return int(data.get("pipeline", {}).get("priority", 50))
    except Exception:  # noqa: BLE001
        return 50


def discover_suppliers(country: str | None = None) -> list[tuple[str, str, Path]]:
    """Return (country_code, supplier_name, config_path) for all matching suppliers.

    Suppliers are discovered by recursively scanning CONFIG_DIR for ``*.yaml``
    files.  The name of the immediate parent directory is used as the country
    code (e.g. ``configs/suppliers/hr/apollo.yaml`` → country ``"hr"``).

    Results are sorted by ``pipeline.priority`` descending (highest priority
    first) so that high-priority suppliers claim ThreadPoolExecutor slots first.
    Suppliers without a ``pipeline`` section default to priority 50.

    Args:
        country: When provided, return only suppliers for that country code.

    Returns:
        List of (country, supplier, path) tuples, ordered by priority DESC.
    """
    results: list[tuple[int, str, str, Path]] = []  # (priority, country, supplier, path)
    for path in CONFIG_DIR.rglob("*.yaml"):
        c = path.parent.name   # immediate parent dir = country code
        s = path.stem          # filename without extension = supplier name
        if country is None or c == country:
            priority = _read_priority(path)
            results.append((priority, c, s, path))

    # Sort by priority DESC, then alphabetically for stable ordering at equal priority
    results.sort(key=lambda t: (-t[0], t[1], t[2]))
    return [(c, s, p) for _, c, s, p in results]


def get_adapter(supplier: str, config: dict[str, Any]) -> Any:
    """Instantiate and return the adapter for the given supplier.

    Delegates to adapters.get_adapter() which checks _ADAPTER_MAP for a custom
    class, then falls back to DefaultAdapter for all standard YAML-driven suppliers.

    Args:
        supplier: Supplier identifier string.
        config: Parsed supplier YAML config.

    Returns:
        An instance of the appropriate adapter class.
    """
    from adapters import get_adapter as _get_adapter
    return _get_adapter(supplier, config)

"""Supplier adapters package.

Most suppliers use DefaultAdapter which reads entirely from YAML config.
Register a custom adapter class in _ADAPTER_MAP only when non-standard
fetch logic is required (e.g. SOAP endpoints, multi-source merge, custom auth).

Example — registering a custom adapter::

    # adapters/myspecial.py
    from adapters.base import DefaultAdapter

    class MySpecialAdapter(DefaultAdapter):
        def fetch(self, skip_fetch=False):
            # custom logic here
            ...

    # In this file:
    from adapters.myspecial import MySpecialAdapter
    _ADAPTER_MAP["myspecial"] = MySpecialAdapter
"""

from __future__ import annotations

from typing import Any

from adapters.base import DefaultAdapter

# Registry for suppliers that need a custom adapter class.
# Key: supplier identifier string (matches YAML filename stem).
# Value: adapter class (must accept config dict as sole __init__ argument).
_ADAPTER_MAP: dict[str, type] = {}


def get_adapter(supplier: str, config: dict[str, Any]) -> DefaultAdapter:
    """Instantiate and return the adapter for the given supplier.

    If the supplier has a custom entry in _ADAPTER_MAP, that class is used.
    Otherwise DefaultAdapter is returned, which handles all standard YAML-driven
    transports (HTTP REST, FTP, SFTP, local file).

    Args:
        supplier: Supplier identifier string (e.g. "apollo", "pulse").
        config: Parsed supplier YAML config.

    Returns:
        An instance of the appropriate adapter class.
    """
    cls = _ADAPTER_MAP.get(supplier, DefaultAdapter)
    return cls(config)

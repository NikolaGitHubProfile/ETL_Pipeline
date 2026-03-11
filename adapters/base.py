"""Default adapter for all supplier data sources.

Adapters are responsible ONLY for fetching raw data from their respective source.
Business logic (transforms, merging, validation) belongs in other modules.

Most suppliers use DefaultAdapter directly — no per-supplier .py file required.
Create a subclass only when custom fetch logic is needed (e.g. SOAP, multi-source merge).
"""

from __future__ import annotations

from typing import Any

import structlog

from fetchers import get_fetcher


class DefaultAdapter:
    """Concrete adapter that delegates fetch to the fetcher factory.

    Covers the vast majority of suppliers where all transport and parsing
    is fully described by the YAML config (source.type, source.format,
    source.auth, source.pagination).

    To add a supplier with non-standard fetch logic, subclass DefaultAdapter
    and register it in adapters/__init__.py _ADAPTER_MAP.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        """Initialise the adapter with a supplier config dict.

        Args:
            config: Parsed YAML config for this supplier (source, field_mapping, etc.)
        """
        self.config = config
        self.logger = structlog.get_logger().bind(adapter=self.__class__.__name__)

    def fetch(self, skip_fetch: bool = False) -> list[dict[str, Any]]:
        """Fetch raw data from the supplier source via the fetcher factory.

        Args:
            skip_fetch: When True, read from the cached _latest snapshot instead
                of connecting to the remote source.

        Returns:
            A list of dicts, one per product row, using supplier field names.
            Field mapping to internal names is handled by the transform runner.
        """
        return get_fetcher(self.config, skip_fetch=skip_fetch).fetch()


# Backward-compatible alias — existing code that imports BaseAdapter still works
BaseAdapter = DefaultAdapter

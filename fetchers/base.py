"""Abstract base class for all fetchers.

Each fetcher handles one transport type (FTP, SFTP, REST API, local file).
Fetchers are responsible for transport + parsing only — no transforms, no merging.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import structlog


class BaseFetcher(ABC):
    """Base class for all transport fetchers.

    Subclasses implement fetch() for a specific transport protocol.
    Business logic (transforms, merging) belongs outside this module.
    """

    def __init__(self, config: dict[str, Any], skip_fetch: bool = False) -> None:
        """Initialise with a parsed supplier YAML config.

        Args:
            config: Full parsed YAML for one supplier (source, field_mapping, etc.)
            skip_fetch: When True, read from the cached _latest file instead of
                fetching from the remote source.
        """
        self.config = config
        self.supplier = config.get("supplier", "unknown")
        self.skip_fetch = skip_fetch
        self.logger = structlog.get_logger().bind(
            fetcher=self.__class__.__name__,
            supplier=self.supplier,
        )

    @abstractmethod
    def fetch(self) -> list[dict[str, Any]]:
        """Fetch and parse the supplier feed.

        When self.skip_fetch is True, implementations must read from the
        _latest_path() cache instead of connecting to the remote source.

        Returns:
            List of product dicts using supplier field names.
            Field mapping to internal names is handled by the transform runner.
        """
        ...

    def _latest_path(self, ext: str) -> Path:
        """Return the fixed path for the cached latest feed snapshot.

        Args:
            ext: File extension including the dot, e.g. ".json", ".xml".

        Returns:
            Path like data/raw/<supplier>/<supplier>_latest<ext>.
        """
        country = self.config.get("country", "unknown")
        raw_dir = Path("data/raw") / country / self.supplier
        raw_dir.mkdir(parents=True, exist_ok=True)
        return raw_dir / f"{self.supplier}_latest{ext}"

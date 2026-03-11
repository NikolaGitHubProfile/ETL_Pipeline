"""Local file fetcher — reads a feed file directly from the local filesystem.

Used for dry-runs, tests, and development without network access.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fetchers.base import BaseFetcher
from fetchers import parsers


class LocalFileFetcher(BaseFetcher):
    """Fetch a supplier feed from a local file.

    The path is taken directly from ``source.path`` in the YAML config.
    No download, no temp files — just parse and return.

    --skip-fetch has no effect for this fetcher type: the source is already local.
    """

    def fetch(self) -> list[dict[str, Any]]:
        """Parse the local feed file and return rows.

        Returns:
            List of product dicts with supplier field names.

        Raises:
            FileNotFoundError: If the configured path does not exist.
        """
        src = self.config["source"]
        path = Path(src["path"])

        self.logger.info("local_fetcher_start", path=str(path))
        rows = parsers.parse_file(path, src)
        self.logger.info("local_fetcher_complete", row_count=len(rows))
        return rows

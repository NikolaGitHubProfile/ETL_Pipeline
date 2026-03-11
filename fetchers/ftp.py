"""FTP fetcher — downloads a feed file from an FTP server and parses it.

Credentials are read from environment variables named in the supplier YAML.
"""

from __future__ import annotations

import os
from typing import Any

from fetchers.base import BaseFetcher
from fetchers import parsers
from ftp.client import FTPClient

# Map format name to file extension for the temp file
_FORMAT_EXT: dict[str, str] = {
    "xml": ".xml",
    "json": ".json",
    "csv": ".csv",
    "xlsx": ".xlsx",
}


class FtpFetcher(BaseFetcher):
    """Fetch a supplier feed file from an FTP server.

    Downloads the file directly to the _latest snapshot path, parses it, and
    keeps it in place for --skip-fetch reuse.  No separate temp file is created.
    """

    def fetch(self) -> list[dict[str, Any]]:
        """Download and parse the supplier feed from FTP.

        When self.skip_fetch is True, reads from the cached _latest snapshot
        instead of connecting to the FTP server.

        Returns:
            List of product dicts with supplier field names.

        Raises:
            FileNotFoundError: If skip_fetch=True and no cached snapshot exists.
            KeyError: If a required env variable is missing.
            ftplib.all_errors: If the FTP connection or download fails.
        """
        src = self.config["source"]
        fmt: str = src.get("format", "xml").lower()
        ext = _FORMAT_EXT.get(fmt, f".{fmt}")
        latest = self._latest_path(ext)

        if self.skip_fetch:
            if not latest.exists():
                raise FileNotFoundError(
                    f"--skip-fetch: no cached snapshot at {latest}. "
                    "Run without --skip-fetch first to create it."
                )
            self.logger.info("ftp_fetcher_skip_fetch", path=str(latest))
            return parsers.parse_file(latest, src)

        host = os.environ[src["host_env"]]
        user = os.environ[src["user_env"]]
        password = os.environ[src["pass_env"]]
        port: int = src.get("port", 21)
        timeout: float = float(src.get("timeout", 60.0))
        remote_path: str = src["path"]

        self.logger.info("ftp_fetcher_start", remote_path=remote_path, format=fmt)
        with FTPClient(host, user, password, port, timeout=timeout) as ftp:
            ftp.download(remote_path, latest)

        products = parsers.parse_file(latest, src)
        self.logger.info("ftp_fetcher_complete", row_count=len(products))
        return products

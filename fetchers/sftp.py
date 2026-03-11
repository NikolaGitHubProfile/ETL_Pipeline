"""SFTP fetcher — downloads a feed file from an SFTP server via paramiko.

Credentials are read from environment variables named in the supplier YAML.
Supports both password auth and SSH private key auth (key_env).
"""

from __future__ import annotations

import os
from typing import Any

import paramiko

from fetchers.base import BaseFetcher
from fetchers import parsers

_FORMAT_EXT: dict[str, str] = {
    "xml": ".xml",
    "json": ".json",
    "csv": ".csv",
    "xlsx": ".xlsx",
}


class SftpFetcher(BaseFetcher):
    """Fetch a supplier feed file from an SFTP server.

    Downloads the file directly to the _latest snapshot path, parses it, and
    keeps it in place for --skip-fetch reuse.  No separate temp file is created.

    Auth priority:
        1. SSH private key, if ``key_env`` is set and points to a key file path.
        2. Password auth, using ``pass_env``.
    """

    def fetch(self) -> list[dict[str, Any]]:
        """Download and parse the supplier feed from SFTP.

        When self.skip_fetch is True, reads from the cached _latest snapshot
        instead of connecting to the SFTP server.

        Returns:
            List of product dicts with supplier field names.

        Raises:
            FileNotFoundError: If skip_fetch=True and no cached snapshot exists.
            KeyError: If a required env variable is missing.
            paramiko.SSHException: If the SFTP connection fails.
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
            self.logger.info("sftp_fetcher_skip_fetch", path=str(latest))
            return parsers.parse_file(latest, src)

        host = os.environ[src["host_env"]]
        user = os.environ[src["user_env"]]
        port: int = src.get("port", 22)
        timeout: float = float(src.get("timeout", 60.0))
        remote_path: str = src["path"]

        self.logger.info("sftp_fetcher_start", remote_path=remote_path, format=fmt)
        ssh = self._connect(src, host, user, port, timeout=timeout)
        sftp = ssh.open_sftp()
        try:
            sftp.get(remote_path, str(latest))
        finally:
            sftp.close()
            ssh.close()

        products = parsers.parse_file(latest, src)
        self.logger.info("sftp_fetcher_complete", row_count=len(products))
        return products

    def _connect(self, src: dict[str, Any], host: str, user: str, port: int, timeout: float = 60.0) -> paramiko.SSHClient:
        """Open an SSH connection using key auth or password auth.

        Args:
            src: The ``source`` section of the supplier YAML config.
            host: SFTP server hostname.
            user: SSH username.
            port: SSH port.
            timeout: Connection timeout in seconds (default 60).

        Returns:
            Connected paramiko SSHClient.
        """
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        key_env = src.get("key_env")
        if key_env and os.environ.get(key_env):
            key_path = os.environ[key_env]
            self.logger.info("sftp_auth_key", key_path=key_path)
            ssh.connect(host, port=port, username=user, key_filename=key_path, timeout=timeout)
        else:
            password = os.environ[src["pass_env"]]
            self.logger.info("sftp_auth_password")
            ssh.connect(host, port=port, username=user, password=password, timeout=timeout)

        return ssh

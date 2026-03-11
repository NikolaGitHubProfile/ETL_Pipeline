"""FTP/SFTP helper: download, atomic upload, and rename operations."""

from __future__ import annotations

import ftplib
from pathlib import Path
from typing import Any

import structlog


class FTPClient:
    """FTP client wrapper providing download, atomic upload, and rename.

    Use as a context manager to ensure the connection is always closed:

        with FTPClient(host, user, password) as ftp:
            ftp.download("/remote/file.xml", Path("local/file.xml"))
    """

    def __init__(self, host: str, user: str, password: str, port: int = 21, timeout: float = 60.0) -> None:
        """Initialise with connection parameters (no connection made yet).

        Args:
            host: FTP server hostname or IP.
            user: FTP username.
            password: FTP password.
            port: FTP port (default 21).
            timeout: Socket timeout in seconds for connect and all subsequent operations (default 60).
        """
        self.host = host
        self.user = user
        self.password = password
        self.port = port
        self.timeout = timeout
        self._ftp: ftplib.FTP | None = None
        self.logger = structlog.get_logger().bind(ftp_host=host)

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> "FTPClient":
        self._connect()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._disconnect()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def _connect(self) -> None:
        """Open and authenticate an FTP connection."""
        self.logger.info("ftp_connecting", port=self.port)
        ftp = ftplib.FTP(timeout=self.timeout)
        ftp.connect(host=self.host, port=self.port)
        ftp.login(user=self.user, passwd=self.password)
        ftp.encoding = "utf-8"
        self._ftp = ftp
        self.logger.info("ftp_connected")

    def _disconnect(self) -> None:
        """Close the FTP connection gracefully."""
        if self._ftp is not None:
            try:
                self._ftp.quit()
                self.logger.info("ftp_disconnected")
            except Exception:
                # quit() can fail if the server already closed the connection
                self._ftp.close()
            finally:
                self._ftp = None

    # ------------------------------------------------------------------
    # Public operations
    # ------------------------------------------------------------------

    def download(self, remote_path: str, local_path: Path) -> None:
        """Download a file from the FTP server.

        Args:
            remote_path: Absolute path on the FTP server.
            local_path: Local filesystem path to write the file to.
        """
        assert self._ftp is not None, "Not connected — use FTPClient as a context manager"
        local_path.parent.mkdir(parents=True, exist_ok=True)
        self.logger.info("ftp_download_start", remote_path=remote_path, local_path=str(local_path))
        with open(local_path, "wb") as fh:
            self._ftp.retrbinary(f"RETR {remote_path}", fh.write)
        self.logger.info("ftp_download_complete", remote_path=remote_path, local_path=str(local_path))

    def upload_atomic(self, local_path: Path, remote_path: str) -> None:
        """Upload a file atomically: write to a temp remote path, then rename.

        This prevents consumers from reading a partially-written file.

        Implementation note — delete before rename:
            The ideal atomic pattern is STOR to .tmp → RNTO to final, which
            guarantees consumers always see either the old complete file or the
            new complete file.  However, some FTP servers (e.g. FileZilla Server)
            return 550 when RNTO targets an existing file.  To handle this, the
            old destination is deleted before the rename.  This creates a
            negligible gap (~milliseconds on a local network) where the file does
            not exist.  For this pipeline's use case (internal FTP, manual
            consumer access) that gap is acceptable.  If strict zero-downtime
            atomicity is required in the future, the FTP server must be
            reconfigured to allow RNTO overwrite, or a different transfer
            strategy (e.g. direct STOR to final path) should be adopted.

        Args:
            local_path: Local file to upload.
            remote_path: Final remote path after atomic rename.
        """
        assert self._ftp is not None, "Not connected — use FTPClient as a context manager"
        tmp_remote = remote_path + ".tmp"
        self.logger.info("ftp_upload_start", local_path=str(local_path), remote_path=remote_path)
        with open(local_path, "rb") as fh:
            self._ftp.storbinary(f"STOR {tmp_remote}", fh)
        # Some FTP servers reject RNTO when the destination already exists.
        # Delete the old file first so the rename always succeeds.
        try:
            self._ftp.delete(remote_path)
        except ftplib.error_perm:
            pass  # File does not exist yet — first run, nothing to delete
        try:
            self.rename(tmp_remote, remote_path)
        except Exception:
            # Rename failed — clean up the orphaned .tmp so it doesn't accumulate.
            try:
                self._ftp.delete(tmp_remote)
                self.logger.warning("ftp_upload_tmp_cleaned", tmp_remote=tmp_remote)
            except Exception:
                self.logger.warning("ftp_upload_tmp_cleanup_failed", tmp_remote=tmp_remote)
            raise
        self.logger.info("ftp_upload_complete", remote_path=remote_path)

    def rename(self, remote_old: str, remote_new: str) -> None:
        """Rename (move) a file on the FTP server.

        Args:
            remote_old: Current remote path.
            remote_new: New remote path.
        """
        assert self._ftp is not None, "Not connected — use FTPClient as a context manager"
        self.logger.info("ftp_rename", remote_old=remote_old, remote_new=remote_new)
        self._ftp.rename(remote_old, remote_new)

    def ensure_dir(self, remote_dir: str) -> None:
        """Create a remote directory if it does not already exist.

        FTP error 550 ("directory already exists") is silently ignored.
        Any other error is re-raised so genuine permission problems are visible.

        Args:
            remote_dir: Absolute path of the directory to create on the FTP server.
        """
        assert self._ftp is not None, "Not connected — use FTPClient as a context manager"
        try:
            self._ftp.mkd(remote_dir)
            self.logger.info("ftp_mkdir", remote_dir=remote_dir)
        except ftplib.error_perm as exc:
            # 550 = directory already exists — not an error
            if "550" not in str(exc):
                raise

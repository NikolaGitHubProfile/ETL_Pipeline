"""Fetcher factory — returns the correct BaseFetcher subclass for a given config.

Usage::

    from fetchers import get_fetcher

    fetcher = get_fetcher(config)   # config["source"]["type"] drives selection
    rows = fetcher.fetch()          # list[dict[str, Any]] with supplier field names
"""

from __future__ import annotations

from typing import Any

from fetchers.base import BaseFetcher
from fetchers.ftp import FtpFetcher
from fetchers.local import LocalFileFetcher
from fetchers.rest import RestApiFetcher
from fetchers.sftp import SftpFetcher

_TYPE_MAP: dict[str, type[BaseFetcher]] = {
    "ftp": FtpFetcher,
    "sftp": SftpFetcher,
    "rest_api": RestApiFetcher,
    "local_file": LocalFileFetcher,
}


def get_fetcher(config: dict[str, Any], skip_fetch: bool = False) -> BaseFetcher:
    """Return the correct fetcher instance for the given supplier config.

    Args:
        config: Parsed supplier YAML config.  Must contain ``source.type``.
        skip_fetch: When True, the returned fetcher will read from the cached
            _latest snapshot instead of connecting to the remote source.

    Returns:
        An instantiated BaseFetcher subclass ready to call .fetch() on.

    Raises:
        ValueError: If ``source.type`` is not one of the registered types.
    """
    source_type: str = config["source"]["type"]
    cls = _TYPE_MAP.get(source_type)
    if cls is None:
        supported = ", ".join(sorted(_TYPE_MAP))
        raise ValueError(
            f"Unknown source type: {source_type!r}. Supported types: {supported}."
        )
    return cls(config, skip_fetch=skip_fetch)


__all__ = ["get_fetcher", "BaseFetcher"]

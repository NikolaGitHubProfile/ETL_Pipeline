"""REST API fetcher — fetches a supplier feed via HTTP using httpx.

Supports 4 auth strategies and 3 pagination modes, all driven by the YAML config.
JSON responses are parsed in-memory; other formats are written directly to the
_latest snapshot path so no redundant copies accumulate on disk.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

from fetchers.base import BaseFetcher
from fetchers import parsers


class RestApiFetcher(BaseFetcher):
    """Fetch a supplier feed from a REST API endpoint.

    Auth strategies (``source.auth.type``):
        - ``basic``  : HTTP Basic auth (username_env / password_env)
        - ``bearer`` : Bearer token (token_env)
        - ``jwt``    : POST to login_url, extract token, use as Bearer; re-login on 401
        - ``api_key``: Key added to a header or query parameter (key_env + header/query_param)

    Pagination strategies (``source.pagination.type``, default ``none``):
        - ``none``  : Single request
        - ``page``  : Increment page_param until empty response or total reached
        - ``cursor``: Follow next_cursor field in each response body
    """

    def fetch(self) -> list[dict[str, Any]]:
        """Fetch and parse the supplier feed from the REST API.

        When self.skip_fetch is True, reads from the cached _latest snapshot
        instead of hitting the remote API.

        Returns:
            List of product dicts with supplier field names.

        Raises:
            FileNotFoundError: If skip_fetch=True and no cached snapshot exists.
            KeyError: If a required env variable is missing.
            httpx.HTTPStatusError: On non-2xx responses (after retrying JWT auth once).
        """
        src = self.config["source"]
        fmt = src.get("format", "json").lower()

        if self.skip_fetch:
            return self._load_latest(fmt)

        auth_cfg = src.get("auth", {})
        pagination_cfg = src.get("pagination", {})
        timeout = float(src.get("timeout", 60.0))

        self.logger.info("rest_fetcher_start", url=src["url"], format=fmt)
        headers = self._build_auth_headers(auth_cfg)
        rows = self._paginate(src["url"], headers, auth_cfg, pagination_cfg, fmt, timeout)

        # Save snapshot for future --skip-fetch runs (JSON only; non-JSON is written
        # directly to _latest during _parse_response).
        if fmt == "json":
            self._save_latest_json(rows)

        self.logger.info("rest_fetcher_complete", row_count=len(rows))
        return rows

    def _load_latest(self, fmt: str) -> list[dict[str, Any]]:
        """Load the cached latest snapshot when --skip-fetch is active.

        Args:
            fmt: Feed format (json | xml | csv | xlsx).

        Returns:
            List of product dicts parsed from the cached file.

        Raises:
            FileNotFoundError: If no cached snapshot exists yet.
        """
        ext = ".json" if fmt == "json" else f".{fmt}"
        ext_map = {"xml": ".xml", "csv": ".csv", "xlsx": ".xlsx"}
        ext = ".json" if fmt == "json" else ext_map.get(fmt, f".{fmt}")
        latest = self._latest_path(ext)
        if not latest.exists():
            raise FileNotFoundError(
                f"--skip-fetch: no cached snapshot at {latest}. "
                "Run without --skip-fetch first to create it."
            )
        self.logger.info("rest_fetcher_skip_fetch", path=str(latest))
        if fmt == "json":
            with open(latest, encoding="utf-8") as fh:
                return json.load(fh)
        return parsers.parse_file(latest, self.config["source"])

    def _save_latest_json(self, rows: list[dict[str, Any]]) -> None:
        """Atomically save the accumulated JSON rows as the latest snapshot.

        Args:
            rows: All fetched rows from the paginated JSON feed.
        """
        latest = self._latest_path(".json")
        tmp = latest.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        tmp.replace(latest)
        self.logger.debug("rest_fetcher_saved_latest", path=str(latest))

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    def _build_auth_headers(self, auth_cfg: dict[str, Any]) -> dict[str, str]:
        """Build HTTP headers (or query params placeholder) for authentication.

        For ``api_key`` with ``query_param``, the key is embedded in the returned
        dict under the special key ``"__query_param__"`` so _fetch_page can forward
        it as a query parameter rather than a header.

        Args:
            auth_cfg: The ``source.auth`` section from the YAML config.

        Returns:
            Dict of HTTP headers (and optionally __query_param__ entry).

        Raises:
            ValueError: If an unknown auth type is specified.
        """
        auth_type = auth_cfg.get("type", "none")

        if auth_type in ("none", ""):
            return {}

        if auth_type == "basic":
            username = os.environ[auth_cfg["username_env"]]
            password = os.environ[auth_cfg["password_env"]]
            import base64
            token = base64.b64encode(f"{username}:{password}".encode()).decode()
            return {"Authorization": f"Basic {token}"}

        if auth_type == "bearer":
            token = os.environ[auth_cfg["token_env"]]
            return {"Authorization": f"Bearer {token}"}

        if auth_type == "jwt":
            timeout = float(self.config["source"].get("timeout", 60.0))
            token = self._jwt_login(auth_cfg, timeout=timeout)
            return {"Authorization": f"Bearer {token}"}

        if auth_type == "jwt_body":
            timeout = float(self.config["source"].get("timeout", 60.0))
            token = self._jwt_login(auth_cfg, timeout=timeout)
            body_key = auth_cfg.get("body_key", "jwt")
            return {"__jwt_body__": json.dumps({body_key: token})}

        if auth_type == "api_key":
            key = os.environ[auth_cfg["key_env"]]
            if "header" in auth_cfg:
                return {auth_cfg["header"]: key}
            if "query_param" in auth_cfg:
                return {"__query_param__": f"{auth_cfg['query_param']}={key}"}
            raise ValueError("api_key auth requires either 'header' or 'query_param' in config")

        if auth_type == "query_params":
            return {
                f"__qp_{pname}__": os.environ[env_var]
                for pname, env_var in auth_cfg.get("params", {}).items()
            }

        raise ValueError(f"Unknown auth type: {auth_type!r}. Expected: basic, bearer, jwt, jwt_body, api_key, query_params.")

    def _jwt_login(
        self,
        auth_cfg: dict[str, Any],
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> str:
        """POST credentials to the login URL and extract the JWT token.

        Args:
            auth_cfg: The ``source.auth`` section from the YAML config.
            timeout: HTTP timeout in seconds (default 60).
            client: Optional httpx.Client to reuse connections.  When None a
                one-shot request is made using the module-level httpx.post().

        Returns:
            JWT token string.

        Raises:
            httpx.HTTPStatusError: If the login request fails.
            KeyError: If token_field is not present in the login response.
        """
        login_url: str = auth_cfg["login_url"]
        username = os.environ[auth_cfg["username_env"]]
        password = os.environ[auth_cfg["password_env"]]
        token_field: str = auth_cfg.get("token_field", "token")

        self.logger.info("jwt_login", login_url=login_url)
        if client is not None:
            response = client.post(login_url, json={"username": username, "password": password})
        else:
            response = httpx.post(login_url, json={"username": username, "password": password}, timeout=timeout)
        response.raise_for_status()
        return response.json()[token_field]

    # ------------------------------------------------------------------
    # Pagination
    # ------------------------------------------------------------------

    def _paginate(
        self,
        url: str,
        headers: dict[str, str],
        auth_cfg: dict[str, Any],
        pagination_cfg: dict[str, Any],
        fmt: str,
        timeout: float = 30.0,
    ) -> list[dict[str, Any]]:
        """Fetch all pages and accumulate rows.

        Opens a single httpx.Client for the entire paginated session so that
        TCP+TLS connections are reused across pages instead of being re-established
        per request.

        Args:
            url: Base API URL.
            headers: Auth headers.
            auth_cfg: Auth section (needed for JWT re-login on 401).
            pagination_cfg: Pagination section from the supplier YAML.
            fmt: Feed format (json | csv | xlsx | xml).
            timeout: HTTP timeout in seconds.

        Returns:
            All rows from all pages combined.
        """
        pagination_type = pagination_cfg.get("type", "none")
        all_rows: list[dict[str, Any]] = []

        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            if pagination_type == "none":
                response = self._fetch_page(url, headers, params={}, client=client)
                if response.status_code == 401 and auth_cfg.get("type") in ("jwt", "jwt_body"):
                    headers = self._build_auth_headers(auth_cfg)
                    response = self._fetch_page(url, headers, params={}, client=client)
                response.raise_for_status()
                all_rows = self._parse_response(response, fmt)

            elif pagination_type == "page":
                page_param: str = pagination_cfg.get("page_param", "page")
                size_param: str = pagination_cfg.get("size_param", "per_page")
                size: int = pagination_cfg.get("size", 100)
                page = 1
                while True:
                    params = {page_param: page, size_param: size}
                    response = self._fetch_page(url, headers, params=params, client=client)
                    if response.status_code == 401 and auth_cfg.get("type") in ("jwt", "jwt_body"):
                        headers = self._build_auth_headers(auth_cfg)
                        response = self._fetch_page(url, headers, params=params, client=client)
                    response.raise_for_status()
                    page_rows = self._parse_response(response, fmt)
                    if not page_rows:
                        break
                    all_rows.extend(page_rows)
                    page += 1

            elif pagination_type == "cursor":
                params: dict[str, Any] = {}
                while True:
                    response = self._fetch_page(url, headers, params=params, client=client)
                    if response.status_code == 401 and auth_cfg.get("type") in ("jwt", "jwt_body"):
                        headers = self._build_auth_headers(auth_cfg)
                        response = self._fetch_page(url, headers, params=params, client=client)
                    response.raise_for_status()
                    page_rows = self._parse_response(response, fmt)
                    all_rows.extend(page_rows)

                    body = response.json() if fmt == "json" else {}
                    next_cursor = body.get("next_cursor")
                    if not next_cursor:
                        break
                    params = {"cursor": next_cursor}

            elif pagination_type == "offset":
                limit = int(pagination_cfg.get("limit", 100))
                limit_param = str(pagination_cfg.get("limit_param", "limit"))
                offset_param = str(pagination_cfg.get("offset_param", "offset"))
                offset = 0
                while True:
                    params = {limit_param: limit, offset_param: offset}
                    response = self._fetch_page(url, headers, params=params, client=client)
                    if response.status_code == 401 and auth_cfg.get("type") in ("jwt", "jwt_body"):
                        headers = self._build_auth_headers(auth_cfg)
                        response = self._fetch_page(url, headers, params=params, client=client)
                    response.raise_for_status()
                    page_rows = self._parse_response(response, fmt)
                    if not page_rows:
                        break
                    all_rows.extend(page_rows)
                    if len(page_rows) < limit:
                        break  # last page
                    offset += limit

            else:
                raise ValueError(f"Unknown pagination type: {pagination_type!r}. Expected: none, page, cursor, offset.")

        return all_rows

    def _fetch_page(
        self,
        url: str,
        headers: dict[str, str],
        params: dict[str, Any],
        client: httpx.Client | None = None,
    ) -> httpx.Response:
        """Execute a single HTTP GET (or POST for jwt_body) request.

        Strips the internal ``__query_param__`` sentinel from headers and injects
        it as a proper query parameter.

        Args:
            url: Request URL.
            headers: HTTP headers (may include __query_param__ sentinel).
            params: URL query parameters.
            client: Shared httpx.Client for connection reuse.  When None a
                one-shot module-level call is used (kept for test compatibility).

        Returns:
            httpx.Response (not yet raise_for_status'd — caller decides).
        """
        merged_params: dict[str, Any] = dict(params)

        # Handle jwt_body sentinel — POST with JWT in body instead of Authorization header
        jwt_body_raw = headers.get("__jwt_body__")
        if jwt_body_raw:
            clean_headers = {
                k: v for k, v in headers.items()
                if k not in ("__jwt_body__", "__query_param__")
                and not (k.startswith("__qp_") and k.endswith("__"))
            }
            if client is not None:
                return client.post(url, json=json.loads(jwt_body_raw),
                                   params=merged_params, headers=clean_headers)
            return httpx.post(url, json=json.loads(jwt_body_raw),
                              params=merged_params, headers=clean_headers)

        # Handle legacy single query-param sentinel (__query_param__)
        sentinel = headers.get("__query_param__")
        if sentinel:
            key, _, value = sentinel.partition("=")
            merged_params[key] = value

        # Handle multi query-param sentinels (__qp_<name>__)
        for hkey, hval in headers.items():
            if hkey.startswith("__qp_") and hkey.endswith("__"):
                param_name = hkey[5:-2]  # strip __qp_ prefix and __ suffix
                merged_params[param_name] = hval

        clean_headers = {
            k: v for k, v in headers.items()
            if k != "__query_param__" and not (k.startswith("__qp_") and k.endswith("__"))
        }

        if client is not None:
            return client.get(url, headers=clean_headers, params=merged_params)
        return httpx.get(url, headers=clean_headers, params=merged_params, follow_redirects=True)

    def _parse_response(self, response: httpx.Response, fmt: str) -> list[dict[str, Any]]:
        """Parse an HTTP response body into a list of row dicts.

        For JSON, parses in-memory.  For other formats, writes directly to the
        _latest snapshot path (single file, no timestamped copy).

        Args:
            response: Completed httpx.Response with a 2xx status.
            fmt: Feed format string (json | xml | csv | xlsx).

        Returns:
            List of product dicts.
        """
        src = self.config["source"]

        if fmt == "json":
            data = response.json()
            root_key = src.get("json_root_key")
            if root_key is not None:
                data = data[root_key]
            if not isinstance(data, list):
                raise ValueError(
                    f"Expected JSON list after unwrapping root_key={root_key!r}, got {type(data).__name__}"
                )
            return data

        # For non-JSON formats, write directly to the _latest path — one file only.
        ext_map = {"xml": ".xml", "csv": ".csv", "xlsx": ".xlsx"}
        ext = ext_map.get(fmt, f".{fmt}")
        latest_path = self._latest_path(ext)

        # Guard: if the server returned HTML/text instead of the expected binary
        # format (e.g. rate-limit page, error page with 200 status), raise before
        # writing a corrupt snapshot that would break future --skip-fetch runs.
        content_type = response.headers.get("content-type", "").lower()
        expected_binary = fmt in ("xml", "csv", "xlsx")
        is_html = "text/html" in content_type
        if expected_binary and is_html:
            preview = response.text[:200].strip()
            raise ValueError(
                f"Expected {fmt.upper()} response but got HTML (content-type: {content_type!r}). "
                f"Server may be returning an error page. Preview: {preview!r}"
            )

        latest_path.write_bytes(response.content)
        return parsers.parse_file(latest_path, src)

"""Unit tests for RestApiFetcher._build_auth_headers().

No network calls are made — httpx is mocked via pytest-mock where needed.
The JWT login test mocks httpx.post to avoid a real HTTP request.
"""

from __future__ import annotations

import base64
import os

import pytest

from fetchers.rest import RestApiFetcher


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_fetcher(source_override: dict) -> RestApiFetcher:
    """Build a minimal RestApiFetcher with the given source section."""
    config = {
        "supplier": "test_supplier",
        "source": {
            "type": "rest_api",
            "url": "https://api.example.com/products",
            "format": "json",
            **source_override,
        },
    }
    return RestApiFetcher(config)


# ===========================================================================
# bearer
# ===========================================================================


class TestBearerAuth:
    def test_returns_bearer_header(self, monkeypatch):
        monkeypatch.setenv("TEST_TOKEN", "secret-abc")
        fetcher = _make_fetcher({"auth": {"type": "bearer", "token_env": "TEST_TOKEN"}})
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        assert headers == {"Authorization": "Bearer secret-abc"}

    def test_missing_env_raises(self, monkeypatch):
        monkeypatch.delenv("MISSING_TOKEN", raising=False)
        fetcher = _make_fetcher({"auth": {"type": "bearer", "token_env": "MISSING_TOKEN"}})
        with pytest.raises(KeyError):
            fetcher._build_auth_headers(fetcher.config["source"]["auth"])


# ===========================================================================
# basic
# ===========================================================================


class TestBasicAuth:
    def test_returns_basic_header(self, monkeypatch):
        monkeypatch.setenv("TEST_USER", "alice")
        monkeypatch.setenv("TEST_PASS", "p@ssword")
        fetcher = _make_fetcher({
            "auth": {"type": "basic", "username_env": "TEST_USER", "password_env": "TEST_PASS"}
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        expected_token = base64.b64encode(b"alice:p@ssword").decode()
        assert headers == {"Authorization": f"Basic {expected_token}"}

    def test_missing_env_raises(self, monkeypatch):
        monkeypatch.delenv("MISSING_USER", raising=False)
        monkeypatch.delenv("MISSING_PASS", raising=False)
        fetcher = _make_fetcher({
            "auth": {"type": "basic", "username_env": "MISSING_USER", "password_env": "MISSING_PASS"}
        })
        with pytest.raises(KeyError):
            fetcher._build_auth_headers(fetcher.config["source"]["auth"])


# ===========================================================================
# jwt
# ===========================================================================


class TestJwtAuth:
    def test_posts_to_login_url_and_returns_bearer(self, monkeypatch, mocker):
        monkeypatch.setenv("JWT_USER", "admin")
        monkeypatch.setenv("JWT_PASS", "hunter2")

        mock_response = mocker.MagicMock()
        mock_response.raise_for_status = mocker.MagicMock()
        mock_response.json.return_value = {"token": "jwt-xyz-789"}

        mock_post = mocker.patch("fetchers.rest.httpx.post", return_value=mock_response)

        fetcher = _make_fetcher({
            "auth": {
                "type": "jwt",
                "login_url": "https://api.example.com/auth/login",
                "username_env": "JWT_USER",
                "password_env": "JWT_PASS",
                "token_field": "token",
            }
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])

        mock_post.assert_called_once_with(
            "https://api.example.com/auth/login",
            json={"username": "admin", "password": "hunter2"},
            timeout=60.0,
        )
        assert headers == {"Authorization": "Bearer jwt-xyz-789"}

    def test_default_token_field(self, monkeypatch, mocker):
        """If token_field is absent from config, defaults to "token"."""
        monkeypatch.setenv("JWT_USER2", "user")
        monkeypatch.setenv("JWT_PASS2", "pass")

        mock_response = mocker.MagicMock()
        mock_response.raise_for_status = mocker.MagicMock()
        mock_response.json.return_value = {"token": "default-field-token"}
        mocker.patch("fetchers.rest.httpx.post", return_value=mock_response)

        fetcher = _make_fetcher({
            "auth": {
                "type": "jwt",
                "login_url": "https://api.example.com/auth",
                "username_env": "JWT_USER2",
                "password_env": "JWT_PASS2",
                # no token_field → should default to "token"
            }
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        assert headers["Authorization"] == "Bearer default-field-token"


# ===========================================================================
# api_key
# ===========================================================================


class TestApiKeyAuth:
    def test_custom_header(self, monkeypatch):
        monkeypatch.setenv("API_KEY", "key-abc-123")
        fetcher = _make_fetcher({
            "auth": {"type": "api_key", "key_env": "API_KEY", "header": "X-Api-Key"}
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        assert headers == {"X-Api-Key": "key-abc-123"}

    def test_query_param_sets_sentinel(self, monkeypatch):
        monkeypatch.setenv("API_KEY2", "qkey-456")
        fetcher = _make_fetcher({
            "auth": {"type": "api_key", "key_env": "API_KEY2", "query_param": "apikey"}
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        assert headers == {"__query_param__": "apikey=qkey-456"}

    def test_neither_header_nor_query_param_raises(self, monkeypatch):
        monkeypatch.setenv("API_KEY3", "val")
        fetcher = _make_fetcher({
            "auth": {"type": "api_key", "key_env": "API_KEY3"}
        })
        with pytest.raises(ValueError, match="header.*query_param"):
            fetcher._build_auth_headers(fetcher.config["source"]["auth"])

    def test_missing_env_raises(self, monkeypatch):
        monkeypatch.delenv("MISSING_KEY", raising=False)
        fetcher = _make_fetcher({
            "auth": {"type": "api_key", "key_env": "MISSING_KEY", "header": "X-Key"}
        })
        with pytest.raises(KeyError):
            fetcher._build_auth_headers(fetcher.config["source"]["auth"])


# ===========================================================================
# unknown / none
# ===========================================================================


class TestNoAuth:
    def test_no_auth_config_returns_empty_dict(self):
        fetcher = _make_fetcher({})
        headers = fetcher._build_auth_headers({})
        assert headers == {}

    def test_type_none_returns_empty_dict(self):
        fetcher = _make_fetcher({"auth": {"type": "none"}})
        headers = fetcher._build_auth_headers({"type": "none"})
        assert headers == {}

    def test_unknown_auth_type_raises(self):
        fetcher = _make_fetcher({"auth": {"type": "oauth2"}})
        with pytest.raises(ValueError, match="Unknown auth type"):
            fetcher._build_auth_headers({"type": "oauth2"})


# ===========================================================================
# query_params
# ===========================================================================


class TestQueryParamsAuth:
    def test_returns_qp_sentinels_for_each_param(self, monkeypatch):
        monkeypatch.setenv("AVTERA_EMAIL", "user@example.com")
        monkeypatch.setenv("AVTERA_PASSWORD", "secret123")
        fetcher = _make_fetcher({
            "auth": {
                "type": "query_params",
                "params": {
                    "email": "AVTERA_EMAIL",
                    "password": "AVTERA_PASSWORD",
                },
            }
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        assert headers == {
            "__qp_email__": "user@example.com",
            "__qp_password__": "secret123",
        }

    def test_missing_env_raises(self, monkeypatch):
        monkeypatch.delenv("AVTERA_EMAIL_MISSING", raising=False)
        fetcher = _make_fetcher({
            "auth": {
                "type": "query_params",
                "params": {"email": "AVTERA_EMAIL_MISSING"},
            }
        })
        with pytest.raises(KeyError):
            fetcher._build_auth_headers(fetcher.config["source"]["auth"])

    def test_sentinels_injected_as_query_params_in_fetch_page(self, monkeypatch, mocker):
        monkeypatch.setenv("AVTERA_EMAIL", "user@example.com")
        monkeypatch.setenv("AVTERA_PASSWORD", "secret123")
        fetcher = _make_fetcher({
            "auth": {
                "type": "query_params",
                "params": {
                    "email": "AVTERA_EMAIL",
                    "password": "AVTERA_PASSWORD",
                },
            }
        })
        mock_get = mocker.patch("fetchers.rest.httpx.get")
        mock_get.return_value = mocker.MagicMock()

        headers = {
            "__qp_email__": "user@example.com",
            "__qp_password__": "secret123",
        }
        fetcher._fetch_page("https://api.example.com/feed", headers, params={})

        _args, kwargs = mock_get.call_args
        assert kwargs["params"]["email"] == "user@example.com"
        assert kwargs["params"]["password"] == "secret123"
        # Sentinel keys must not appear in real headers
        assert "__qp_email__" not in kwargs["headers"]
        assert "__qp_password__" not in kwargs["headers"]

    def test_empty_params_returns_empty_dict(self):
        fetcher = _make_fetcher({"auth": {"type": "query_params", "params": {}}})
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])
        assert headers == {}


# ===========================================================================
# jwt_body
# ===========================================================================


class TestJwtBodyAuth:
    def test_returns_jwt_body_sentinel(self, monkeypatch, mocker):
        """_build_auth_headers returns a __jwt_body__ sentinel with JSON payload."""
        monkeypatch.setenv("DD_USER", "apiusers")
        monkeypatch.setenv("DD_PASS", "dd")

        mock_response = mocker.MagicMock()
        mock_response.raise_for_status = mocker.MagicMock()
        mock_response.json.return_value = {"jwt": "dekordom-token-xyz"}
        mocker.patch("fetchers.rest.httpx.post", return_value=mock_response)

        fetcher = _make_fetcher({
            "auth": {
                "type": "jwt_body",
                "body_key": "jwt",
                "login_url": "https://dekordom.rs/rest-api/login.php",
                "username_env": "DD_USER",
                "password_env": "DD_PASS",
                "token_field": "jwt",
            }
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])

        assert "__jwt_body__" in headers
        import json
        body = json.loads(headers["__jwt_body__"])
        assert body == {"jwt": "dekordom-token-xyz"}
        assert "Authorization" not in headers

    def test_custom_body_key(self, monkeypatch, mocker):
        """body_key config value is used as the JSON key in the POST body."""
        monkeypatch.setenv("DD_USER", "user")
        monkeypatch.setenv("DD_PASS", "pass")

        mock_response = mocker.MagicMock()
        mock_response.raise_for_status = mocker.MagicMock()
        mock_response.json.return_value = {"access_token": "tok-abc"}
        mocker.patch("fetchers.rest.httpx.post", return_value=mock_response)

        fetcher = _make_fetcher({
            "auth": {
                "type": "jwt_body",
                "body_key": "access_token",
                "login_url": "https://api.example.com/login",
                "username_env": "DD_USER",
                "password_env": "DD_PASS",
                "token_field": "access_token",
            }
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])

        import json
        body = json.loads(headers["__jwt_body__"])
        assert body == {"access_token": "tok-abc"}

    def test_default_body_key_is_jwt(self, monkeypatch, mocker):
        """If body_key is absent from config, defaults to 'jwt'."""
        monkeypatch.setenv("DD_USER", "u")
        monkeypatch.setenv("DD_PASS", "p")

        mock_response = mocker.MagicMock()
        mock_response.raise_for_status = mocker.MagicMock()
        mock_response.json.return_value = {"jwt": "default-key-token"}
        mocker.patch("fetchers.rest.httpx.post", return_value=mock_response)

        fetcher = _make_fetcher({
            "auth": {
                "type": "jwt_body",
                "login_url": "https://api.example.com/login",
                "username_env": "DD_USER",
                "password_env": "DD_PASS",
                "token_field": "jwt",
            }
        })
        headers = fetcher._build_auth_headers(fetcher.config["source"]["auth"])

        import json
        body = json.loads(headers["__jwt_body__"])
        assert "jwt" in body

    def test_fetch_page_sends_post_with_jwt_body(self, monkeypatch, mocker):
        """_fetch_page detects __jwt_body__ and sends a POST request with the token."""
        fetcher = _make_fetcher({})
        mock_post = mocker.patch("fetchers.rest.httpx.post")
        mock_post.return_value = mocker.MagicMock()

        import json
        headers = {"__jwt_body__": json.dumps({"jwt": "test-token"})}
        fetcher._fetch_page("https://api.example.com/products", headers, params={"limit": 100, "offset": 0})

        mock_post.assert_called_once()
        _args, kwargs = mock_post.call_args
        assert kwargs["json"] == {"jwt": "test-token"}
        assert kwargs["params"] == {"limit": 100, "offset": 0}
        # Sentinel must not appear in real headers
        assert "__jwt_body__" not in kwargs.get("headers", {})

    def test_fetch_page_does_not_call_get_for_jwt_body(self, monkeypatch, mocker):
        """When __jwt_body__ is present, httpx.get must NOT be called."""
        fetcher = _make_fetcher({})
        mock_get = mocker.patch("fetchers.rest.httpx.get")
        mock_post = mocker.patch("fetchers.rest.httpx.post", return_value=mocker.MagicMock())

        import json
        headers = {"__jwt_body__": json.dumps({"jwt": "tok"})}
        fetcher._fetch_page("https://api.example.com/products", headers, params={})

        mock_get.assert_not_called()
        mock_post.assert_called_once()


# ===========================================================================
# offset pagination
# ===========================================================================


class TestOffsetPagination:
    def _make_mock_response(self, mocker, rows: list, status_code: int = 200):
        resp = mocker.MagicMock()
        resp.status_code = status_code
        resp.raise_for_status = mocker.MagicMock()
        resp.json.return_value = rows
        return resp

    def test_single_page_less_than_limit(self, mocker):
        """When the first page has fewer rows than limit, pagination stops."""
        fetcher = _make_fetcher({})
        page1 = [{"code": f"P{i}"} for i in range(3)]

        mocker.patch.object(fetcher, "_fetch_page",
                            return_value=self._make_mock_response(mocker, page1))
        mocker.patch.object(fetcher, "_parse_response", return_value=page1)

        result = fetcher._paginate(
            url="https://api.example.com/products",
            headers={},
            auth_cfg={},
            pagination_cfg={"type": "offset", "limit": 100, "limit_param": "limit", "offset_param": "offset"},
            fmt="json",
        )
        assert result == page1

    def test_multiple_pages_accumulated(self, mocker):
        """Rows from all pages are accumulated; stops when a page is smaller than limit."""
        fetcher = _make_fetcher({})
        page1 = [{"code": f"P{i}"} for i in range(100)]
        page2 = [{"code": f"P{i}"} for i in range(100, 145)]

        responses = iter([
            self._make_mock_response(mocker, page1),
            self._make_mock_response(mocker, page2),
        ])
        parse_results = iter([page1, page2])

        mocker.patch.object(fetcher, "_fetch_page", side_effect=lambda *a, **kw: next(responses))
        mocker.patch.object(fetcher, "_parse_response", side_effect=lambda *a, **kw: next(parse_results))

        result = fetcher._paginate(
            url="https://api.example.com/products",
            headers={},
            auth_cfg={},
            pagination_cfg={"type": "offset", "limit": 100},
            fmt="json",
        )
        assert len(result) == 145
        assert result[0]["code"] == "P0"
        assert result[144]["code"] == "P144"

    def test_stops_on_empty_page(self, mocker):
        """Stops immediately if the API returns an empty list."""
        fetcher = _make_fetcher({})
        mocker.patch.object(fetcher, "_fetch_page",
                            return_value=self._make_mock_response(mocker, []))
        mocker.patch.object(fetcher, "_parse_response", return_value=[])

        result = fetcher._paginate(
            url="https://api.example.com/products",
            headers={},
            auth_cfg={},
            pagination_cfg={"type": "offset", "limit": 100},
            fmt="json",
        )
        assert result == []

    def test_offset_increments_correctly(self, mocker):
        """Verifies that _fetch_page is called with the correct offset values."""
        fetcher = _make_fetcher({})
        page1 = [{"code": f"P{i}"} for i in range(100)]
        page2 = [{"code": f"P{i}"} for i in range(100, 110)]

        fetch_calls = []

        def fake_fetch(url, headers, params):
            fetch_calls.append(params.copy())
            if params.get("offset", 0) == 0:
                return self._make_mock_response(mocker, page1)
            return self._make_mock_response(mocker, page2)

        parse_results = iter([page1, page2])
        mocker.patch.object(fetcher, "_fetch_page", side_effect=fake_fetch)
        mocker.patch.object(fetcher, "_parse_response", side_effect=lambda *a, **kw: next(parse_results))

        fetcher._paginate(
            url="https://api.example.com/products",
            headers={},
            auth_cfg={},
            pagination_cfg={"type": "offset", "limit": 100, "limit_param": "limit", "offset_param": "offset"},
            fmt="json",
        )

        assert len(fetch_calls) == 2
        assert fetch_calls[0] == {"limit": 100, "offset": 0}
        assert fetch_calls[1] == {"limit": 100, "offset": 100}

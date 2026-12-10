"""Tests for the requests-based transport and headless sign-in.

No network or Google credentials needed: the HTTP layer is exercised
through a fake requests session, and the token exchange through a
mocked requests.post.
"""

from unittest.mock import MagicMock

import pytest

from classroom_mcp import auth
from classroom_mcp.requests_http import RequestsHttp, _Response


class _FakeRawResponse:
    def __init__(self, status_code=200, reason="OK", content=b'{"ok": true}', headers=None):
        self.status_code = status_code
        self.reason = reason
        self.content = content
        self.headers = headers or {"content-type": "application/json"}


class _FakeSession:
    def __init__(self, raw=None):
        self.raw = raw or _FakeRawResponse()
        self.calls = []

    def request(self, method, url, data=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append(
            {"method": method, "url": url, "data": data, "headers": headers, "timeout": timeout}
        )
        return self.raw


def test_requests_http_returns_status_and_bytes():
    session = _FakeSession()
    http = RequestsHttp(session=session, timeout=5)
    response, content = http.request(
        "https://classroom.googleapis.com/v1/courses",
        method="GET",
        headers={"Authorization": "Bearer x"},
        redirections=5,
        connection_type=None,
    )
    assert response.status == 200
    assert response.reason == "OK"
    assert response.get("content-type") == "application/json"
    assert content == b'{"ok": true}'
    call = session.calls[0]
    assert call["method"] == "GET"
    assert call["headers"] == {"Authorization": "Bearer x"}
    assert call["timeout"] == 5


def test_requests_http_error_status_passes_through():
    session = _FakeSession(_FakeRawResponse(status_code=403, reason="Forbidden", content=b"nope"))
    http = RequestsHttp(session=session)
    response, content = http.request("https://example.invalid/", method="GET")
    assert response.status == 403
    assert content == b"nope"


def test_response_mapping():
    resp = _Response(_FakeRawResponse(headers={"x-a": "1"}))
    assert resp["x-a"] == "1"
    assert "x-a" in resp
    assert resp.get("missing", "d") == "d"


def test_extract_code_from_url():
    url = "http://localhost:8765/?state=abc&code=4/0AbC123&scope=x"
    assert auth._extract_code(url) == "4/0AbC123"
    assert auth._extract_code("  4/0AbC123  ") == "4/0AbC123"


def test_extract_code_from_url_without_code():
    with pytest.raises(RuntimeError, match="No code="):
        auth._extract_code("http://localhost:8765/?state=abc")


def test_exchange_code_builds_credentials(monkeypatch):
    flow = MagicMock()
    flow.client_config = {
        "installed": {
            "client_id": "cid",
            "client_secret": "csecret",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    flow.redirect_uri = "http://localhost:8765/"
    flow.code_verifier = "verifier"

    fake_post = MagicMock()
    fake_post.return_value.status_code = 200
    fake_post.return_value.json.return_value = {
        "access_token": "at",
        "refresh_token": "rt",
        "expires_in": 3600,
        "token_type": "Bearer",
    }
    monkeypatch.setattr(auth.requests, "post", fake_post)

    creds = auth._exchange_code(flow, "4/0AbC123")
    assert creds.token == "at"
    assert creds.refresh_token == "rt"
    assert creds.client_id == "cid"
    posted = fake_post.call_args
    assert posted.args[0] == "https://oauth2.googleapis.com/token"
    assert posted.kwargs["data"]["code"] == "4/0AbC123"
    assert posted.kwargs["data"]["code_verifier"] == "verifier"
    assert posted.kwargs["data"]["grant_type"] == "authorization_code"


def test_exchange_code_failure(monkeypatch):
    flow = MagicMock()
    flow.client_config = {
        "installed": {
            "client_id": "cid",
            "client_secret": "csecret",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    flow.redirect_uri = "http://localhost:8765/"
    flow.code_verifier = "verifier"

    fake_post = MagicMock()
    fake_post.return_value.status_code = 400
    fake_post.return_value.json.return_value = {
        "error": "invalid_grant",
        "error_description": "Bad Request",
    }
    fake_post.return_value.text = "Bad Request"
    monkeypatch.setattr(auth.requests, "post", fake_post)

    with pytest.raises(RuntimeError, match="Google token exchange failed"):
        auth._exchange_code(flow, "expired-code")

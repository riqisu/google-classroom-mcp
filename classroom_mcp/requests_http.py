"""A ``requests``-based HTTP transport for google-api-python-client.

The default transport (httplib2) does not honour the ``HTTPS_PROXY`` /
``HTTP_PROXY`` environment variables, so API calls fail on hosts that can
only reach the internet through an egress proxy — for example Meta's Muse
agent runtime, where every call dies with
``ssl.SSLError: [SSL: WRONG_VERSION_NUMBER]`` because httplib2 tries to
speak TLS straight to the proxy port. ``requests`` (via urllib3) respects
the proxy variables and the ``REQUESTS_CA_BUNDLE`` / ``SSL_CERT_FILE``
CA bundle, so this small adapter makes the server work behind such a
proxy with no other code changes. Use it by wrapping the credentials
yourself — ``AuthorizedHttp(credentials, http=RequestsHttp())`` — and
passing the result as ``http=`` to ``build()``. (Passing ``credentials=``
to ``build()`` does not work: googleapiclient then replaces a
caller-supplied http object with its own httplib2-based AuthorizedHttp,
silently dropping this transport.)

The object mimics the ``httplib2.Http`` interface that
``google_auth_httplib2.AuthorizedHttp`` and ``googleapiclient`` expect:
``request(uri, method, body, headers, ...)`` returns a ``(response,
content)`` pair, where ``response`` exposes ``.status``, ``.reason`` and
``.get()``.
"""

import os

import requests


class _Response:
    """Minimal httplib2-style response backed by a ``requests`` response."""

    def __init__(self, response: requests.Response):
        self.status = response.status_code
        self.reason = response.reason
        self._headers = response.headers

    def get(self, key, default=None):
        return self._headers.get(key, default)

    def __getitem__(self, key):
        return self._headers[key]

    def __contains__(self, key):
        return key in self._headers


class RequestsHttp:
    """httplib2-compatible HTTP client built on ``requests``."""

    def __init__(self, session: requests.Session | None = None, timeout: float | None = None):
        self.session = session or requests.Session()
        self.timeout = (
            timeout
            if timeout is not None
            else float(os.environ.get("CLASSROOM_MCP_HTTP_TIMEOUT", "30"))
        )
        # Attributes google_auth_httplib2.AuthorizedHttp proxies through.
        self.connections: dict = {}
        self.follow_redirects = True

    def request(
        self,
        uri,
        method="GET",
        body=None,
        headers=None,
        redirections=None,
        connection_type=None,
        **kwargs,
    ):
        kwargs.pop("_credential_refresh_attempt", None)
        response = self.session.request(
            method,
            uri,
            data=body,
            headers=headers,
            timeout=self.timeout,
            allow_redirects=True,
        )
        return _Response(response), response.content

    def add_certificate(self, key, cert, domain, password=None):
        raise NotImplementedError("client certificates are not supported by RequestsHttp")

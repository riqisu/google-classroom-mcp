"""OAuth 2.0 helpers for the Google Classroom MCP server.

Only read-only Classroom scopes are requested. Credentials are cached outside
the repository (default: ``~/.google-classroom-mcp/token.json``).
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.rosters.readonly",
    "https://www.googleapis.com/auth/classroom.profile.emails",
    "https://www.googleapis.com/auth/classroom.coursework.me.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.students.readonly",
]

CONFIG_DIR = Path(
    os.environ.get("CLASSROOM_MCP_CONFIG_DIR", Path.home() / ".google-classroom-mcp")
).expanduser()
TOKEN_FILE = Path(
    os.environ.get("CLASSROOM_MCP_TOKEN_FILE", CONFIG_DIR / "token.json")
).expanduser()

AUTH_HELP = (
    "No valid Google credentials found. Run `google-classroom-mcp-auth` once "
    "(or `python -m classroom_mcp.auth`) to sign in, then start the MCP server "
    "again. See the README for Google Cloud setup."
)


def _client_config() -> dict:
    client_id = os.environ.get("CLASSROOM_MCP_CLIENT_ID")
    client_secret = os.environ.get("CLASSROOM_MCP_CLIENT_SECRET")
    if client_id and client_secret:
        return {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        }

    candidate = os.environ.get("CLASSROOM_MCP_CLIENT_SECRET_FILE")
    path = Path(candidate).expanduser() if candidate else CONFIG_DIR / "client_secret.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))

    raise RuntimeError(
        "Google OAuth client not found. Download a Desktop app OAuth client from "
        f"the Google Cloud Console and save it as {CONFIG_DIR / 'client_secret.json'}, "
        "or point CLASSROOM_MCP_CLIENT_SECRET_FILE at it. See the README."
    )


def _load_saved_token() -> Credentials | None:
    raw = None
    inline = os.environ.get("CLASSROOM_MCP_TOKEN_JSON")
    if inline:
        raw = json.loads(inline)
    elif TOKEN_FILE.is_file():
        raw = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))

    if not raw:
        return None

    if not (raw.get("refresh_token") and raw.get("client_id") and raw.get("client_secret")):
        raise RuntimeError(
            f"Token file {TOKEN_FILE} is not in the expected authorized-user format. "
            "Delete it and run `google-classroom-mcp-auth` again."
        )

    return Credentials.from_authorized_user_info(raw, SCOPES)


def save_token(credentials: Credentials) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")


def _extract_code(text: str) -> str:
    """Accept a bare authorization code or a full localhost redirect URL."""
    text = text.strip()
    if text.startswith("http"):
        query = parse_qs(urlparse(text).query)
        codes = query.get("code") or []
        if codes:
            return codes[0]
        raise RuntimeError("No code= parameter found in the pasted URL.")
    return text


def _exchange_code(flow: InstalledAppFlow, code: str) -> Credentials:
    """Exchange an authorization code for tokens.

    Uses a plain ``requests`` POST instead of ``flow.fetch_token()`` so the
    exchange honours the ``HTTPS_PROXY`` / ``HTTP_PROXY`` environment
    variables on hosts that only reach the internet through a proxy.
    """
    config = flow.client_config["installed"]
    response = requests.post(
        config["token_uri"],
        data={
            "code": code,
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "redirect_uri": flow.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": flow.code_verifier,
        },
        timeout=30,
    )
    data = response.json()
    if response.status_code != 200 or "access_token" not in data:
        detail = data.get("error_description") or data.get("error") or response.text
        raise RuntimeError(f"Google token exchange failed: {detail}")
    credentials = Credentials(
        token=data["access_token"],
        refresh_token=data.get("refresh_token"),
        token_uri=config["token_uri"],
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        scopes=SCOPES,
    )
    if data.get("expires_in"):
        credentials.expiry = datetime.now(timezone.utc) + timedelta(
            seconds=int(data["expires_in"])
        )
    return credentials


def run_console_flow() -> Credentials:
    """Headless sign-in: print the auth URL, read the code from stdin.

    For machines without a browser (headless VMs, Muse, SSH sessions):
    the user opens the printed URL on their own device, signs in, grants
    the read-only scopes, and pastes back the ``code=`` value from the
    ``http://localhost:8765/?code=...`` redirect — that page itself will
    not load, but the code is in the address bar. Codes are single-use
    and expire after about 10 minutes, so exchange immediately.
    """
    flow = InstalledAppFlow.from_client_config(_client_config(), SCOPES)
    flow.redirect_uri = "http://localhost:8765/"
    url, _state = flow.authorization_url(access_type="offline", prompt="consent")
    print("Open this URL in your browser and sign in:")
    print(url)
    print()
    print("After granting access you will be redirected to a localhost URL")
    print("that will not load. Paste the full URL or just the code= value:")
    code = _extract_code(input().strip())
    credentials = _exchange_code(flow, code)
    save_token(credentials)
    return credentials


def run_oauth_flow(no_browser: bool = False) -> Credentials:
    if no_browser or os.environ.get("CLASSROOM_MCP_NO_BROWSER") == "1":
        return run_console_flow()
    flow = InstalledAppFlow.from_client_config(_client_config(), SCOPES)
    try:
        credentials = flow.run_local_server(
            port=0,
            access_type="offline",
            prompt="consent",
            open_browser=True,
        )
    except Exception as exc:
        # Headless hosts raise webbrowser.Error ("could not locate runnable
        # browser") here; fall back to the console flow instead of failing.
        print(f"Browser sign-in unavailable ({exc}); switching to console sign-in.")
        return run_console_flow()
    save_token(credentials)
    return credentials


def get_credentials(interactive: bool = False, no_browser: bool = False) -> Credentials:
    credentials = None
    try:
        credentials = _load_saved_token()
    except RuntimeError:
        if not interactive:
            raise
        credentials = None

    if credentials and not credentials.valid and credentials.refresh_token:
        try:
            credentials.refresh(Request())
            save_token(credentials)
        except Exception:
            credentials = None

    if credentials and credentials.valid:
        return credentials

    if interactive:
        return run_oauth_flow(no_browser=no_browser)

    raise RuntimeError(AUTH_HELP)


def main() -> None:
    """Run the interactive Google sign-in flow and cache the token."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="headless sign-in: print the auth URL and read the code from stdin "
        "(also enabled by CLASSROOM_MCP_NO_BROWSER=1)",
    )
    args = parser.parse_args()

    existing = None
    try:
        existing = _load_saved_token()
    except RuntimeError:
        pass

    if existing and existing.valid:
        print(f"Already authorized. Token cached at {TOKEN_FILE}")
        print("Delete that file and re-run this command to switch accounts.")
        return

    get_credentials(interactive=True, no_browser=args.no_browser)
    print(f"Authorized for Google Classroom. Token cached at {TOKEN_FILE}")


if __name__ == "__main__":
    main()

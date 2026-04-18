"""OAuth 2.0 authentication with macOS Keychain token storage."""

import json
from pathlib import Path

import keyring
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from elmsley.config import load_config

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.compose",
]

CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
]

ALL_SCOPES = GMAIL_SCOPES + CALENDAR_SCOPES

_KEYCHAIN_SERVICE = "elmsley"
_KEYCHAIN_USERNAME = "google-oauth-token"


def _save_credentials_to_keychain(creds: Credentials) -> None:
    """Persist OAuth credentials to macOS Keychain."""
    keyring.set_password(_KEYCHAIN_SERVICE, _KEYCHAIN_USERNAME, creds.to_json())


def _load_credentials_from_keychain() -> Credentials | None:
    """Load OAuth credentials from macOS Keychain, or return None."""
    stored = keyring.get_password(_KEYCHAIN_SERVICE, _KEYCHAIN_USERNAME)
    if stored is None:
        return None
    data = json.loads(stored)
    return Credentials.from_authorized_user_info(data, ALL_SCOPES)


def _delete_credentials_from_keychain() -> None:
    """Remove stored OAuth credentials from macOS Keychain if present."""
    try:
        keyring.delete_password(_KEYCHAIN_SERVICE, _KEYCHAIN_USERNAME)
    except keyring.errors.PasswordDeleteError:
        pass


def _get_authenticated_credentials() -> Credentials:
    """Return valid Google OAuth credentials, refreshing or re-authenticating as needed."""
    creds = _load_credentials_from_keychain()

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_credentials_to_keychain(creds)
            return creds
        except RefreshError as exc:
            err = str(exc).lower()
            if "invalid_grant" not in err and "expired or revoked" not in err:
                raise
            _delete_credentials_from_keychain()

    # No valid credentials — run OAuth flow
    config = load_config()
    credentials_path = Path(config.credentials_path).expanduser()
    if not credentials_path.exists():
        raise FileNotFoundError(
            f"OAuth client credentials not found at {credentials_path}. "
            "Download your credentials.json from Google Cloud Console and place it there."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), ALL_SCOPES)
    creds = flow.run_local_server(port=0)
    _save_credentials_to_keychain(creds)
    return creds


def get_gmail_service():  # noqa: ANN201
    """Return an authenticated Gmail API service object."""
    creds = _get_authenticated_credentials()
    return build("gmail", "v1", credentials=creds)


def get_calendar_service():  # noqa: ANN201
    """Return an authenticated Google Calendar API service object."""
    creds = _get_authenticated_credentials()
    return build("calendar", "v3", credentials=creds)

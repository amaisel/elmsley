"""Tests for elmsley.auth — OAuth flow and Keychain storage."""

import json
from unittest.mock import MagicMock, patch

from google.auth.exceptions import RefreshError


class TestKeychainStorage:
    """Tests for Keychain-based credential storage."""

    def test_save_credentials(self) -> None:
        """Verify keyring.set_password is called with serialized credentials."""
        mock_creds = MagicMock()
        mock_creds.to_json.return_value = '{"token": "abc123"}'

        with patch("elmsley.auth.keyring") as mock_keyring:
            from elmsley.auth import _save_credentials_to_keychain

            _save_credentials_to_keychain(mock_creds)

            mock_keyring.set_password.assert_called_once_with(
                "elmsley", "google-oauth-token", '{"token": "abc123"}'
            )

    def test_load_credentials_found(self) -> None:
        """When keyring has stored JSON, return Credentials from it."""
        stored_json = json.dumps(
            {
                "token": "access-tok",
                "refresh_token": "refresh-tok",
                "client_id": "cid",
                "client_secret": "csecret",
            }
        )

        with (
            patch("elmsley.auth.keyring") as mock_keyring,
            patch("elmsley.auth.Credentials") as MockCreds,
        ):
            mock_keyring.get_password.return_value = stored_json
            MockCreds.from_authorized_user_info.return_value = MagicMock()

            from elmsley.auth import _load_credentials_from_keychain

            result = _load_credentials_from_keychain()

            mock_keyring.get_password.assert_called_once_with(
                "elmsley", "google-oauth-token"
            )
            MockCreds.from_authorized_user_info.assert_called_once()
            assert result is not None

    def test_load_credentials_not_found(self) -> None:
        """When keyring returns None, return None."""
        with patch("elmsley.auth.keyring") as mock_keyring:
            mock_keyring.get_password.return_value = None

            from elmsley.auth import _load_credentials_from_keychain

            result = _load_credentials_from_keychain()

            assert result is None


class TestGetService:
    """Tests for Gmail and Calendar service construction."""

    def test_get_gmail_service(self) -> None:
        """Verify build is called with gmail v1."""
        mock_creds = MagicMock()

        with (
            patch(
                "elmsley.auth._get_authenticated_credentials",
                return_value=mock_creds,
            ),
            patch("elmsley.auth.build") as mock_build,
        ):
            from elmsley.auth import get_gmail_service

            get_gmail_service()

            mock_build.assert_called_once_with(
                "gmail", "v1", credentials=mock_creds
            )

    def test_get_calendar_service(self) -> None:
        """Verify build is called with calendar v3."""
        mock_creds = MagicMock()

        with (
            patch(
                "elmsley.auth._get_authenticated_credentials",
                return_value=mock_creds,
            ),
            patch("elmsley.auth.build") as mock_build,
        ):
            from elmsley.auth import get_calendar_service

            get_calendar_service()

            mock_build.assert_called_once_with(
                "calendar", "v3", credentials=mock_creds
            )


class TestAuthenticationRecovery:
    """Tests for refresh-token recovery behavior."""

    def test_revoked_refresh_token_falls_back_to_oauth_flow(self) -> None:
        stale_creds = MagicMock()
        stale_creds.valid = False
        stale_creds.expired = True
        stale_creds.refresh_token = "refresh-token"
        stale_creds.refresh.side_effect = RefreshError(
            "('invalid_grant: Token has been expired or revoked.', {'error': 'invalid_grant'})"
        )

        fresh_creds = MagicMock()
        flow = MagicMock()
        flow.run_local_server.return_value = fresh_creds

        with (
            patch("elmsley.auth._load_credentials_from_keychain", return_value=stale_creds),
            patch("elmsley.auth._save_credentials_to_keychain") as mock_save,
            patch("elmsley.auth.keyring") as mock_keyring,
            patch("elmsley.auth.load_config") as mock_load_config,
            patch("elmsley.auth.Path.exists", return_value=True),
            patch("elmsley.auth.InstalledAppFlow.from_client_secrets_file", return_value=flow),
        ):
            mock_load_config.return_value.credentials_path = "~/.config/elmsley/credentials.json"

            from elmsley.auth import _get_authenticated_credentials

            result = _get_authenticated_credentials()

        assert result is fresh_creds
        stale_creds.refresh.assert_called_once()
        mock_keyring.delete_password.assert_called_once_with("elmsley", "google-oauth-token")
        flow.run_local_server.assert_called_once_with(port=0)
        mock_save.assert_called_once_with(fresh_creds)

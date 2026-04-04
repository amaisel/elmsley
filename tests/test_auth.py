"""Tests for elmsley.auth — OAuth flow and Keychain storage."""

import json
from unittest.mock import MagicMock, patch

import pytest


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

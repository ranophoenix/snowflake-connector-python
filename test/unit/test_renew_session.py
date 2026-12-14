#!/usr/bin/env python
from __future__ import annotations

import logging
import time
from unittest.mock import Mock, PropertyMock

from snowflake.connector.network import (
    SESSION_TOKEN_RENEWAL_MARGIN_SECONDS,
    SnowflakeRestful,
)

from .mock_utils import mock_connection


def test_renew_session():
    OLD_SESSION_TOKEN = "old_session_token"
    OLD_MASTER_TOKEN = "old_master_token"
    NEW_SESSION_TOKEN = "new_session_token"
    NEW_MASTER_TOKEN = "new_master_token"
    connection = mock_connection()
    connection.errorhandler = Mock(return_value=None)
    type(connection)._probe_connection = PropertyMock(return_value=False)

    rest = SnowflakeRestful(
        host="testaccount.snowflakecomputing.com", port=443, connection=connection
    )
    rest._token = OLD_SESSION_TOKEN
    rest._master_token = OLD_MASTER_TOKEN

    # inject a fake method (success)
    def fake_request_exec(**_):
        return {
            "success": True,
            "data": {
                "sessionToken": NEW_SESSION_TOKEN,
                "masterToken": NEW_MASTER_TOKEN,
            },
        }

    rest._request_exec = fake_request_exec

    rest._renew_session()
    assert not rest._connection.errorhandler.called  # no error
    assert rest.master_token == NEW_MASTER_TOKEN
    assert rest.token == NEW_SESSION_TOKEN

    # inject a fake method (failure)
    def fake_request_exec(**_):
        return {"success": False, "message": "failed to renew session", "code": 987654}

    rest._request_exec = fake_request_exec

    rest._renew_session()
    assert rest._connection.errorhandler.called  # error

    # no master token
    del rest._master_token
    rest._renew_session()
    assert rest._connection.errorhandler.called  # error


def test_mask_token_when_renew_session(caplog):
    caplog.set_level(logging.DEBUG)
    OLD_SESSION_TOKEN = "old_session_token"
    OLD_MASTER_TOKEN = "old_master_token"
    NEW_SESSION_TOKEN = "new_session_token"
    NEW_MASTER_TOKEN = "new_master_token"
    connection = mock_connection()
    connection.errorhandler = Mock(return_value=None)
    type(connection)._probe_connection = PropertyMock(return_value=False)

    rest = SnowflakeRestful(
        host="testaccount.snowflakecomputing.com", port=443, connection=connection
    )
    rest._token = OLD_SESSION_TOKEN
    rest._master_token = OLD_MASTER_TOKEN

    # inject a fake method (success)
    def fake_request_exec(**_):
        return {
            "success": True,
            "data": {
                "sessionToken": NEW_SESSION_TOKEN,
                "masterToken": NEW_MASTER_TOKEN,
            },
        }

    rest._request_exec = fake_request_exec

    # no secrets recorded when renew succeed
    rest._renew_session()
    assert "new_session_token" not in caplog.text
    assert "new_master_token" not in caplog.text
    assert "old_session_token" not in caplog.text
    assert "old_master_token" not in caplog.text

    def fake_request_exec(**_):
        return {"success": False, "message": "failed to renew session", "code": 987654}

    rest._request_exec = fake_request_exec

    # no secrets recorded when renew failed
    rest._renew_session()
    assert "new_session_token" not in caplog.text
    assert "new_master_token" not in caplog.text
    assert "old_session_token" not in caplog.text
    assert "old_master_token" not in caplog.text


def _rest_with_tokens(expires_in: float | None) -> SnowflakeRestful:
    connection = mock_connection()
    connection.errorhandler = Mock(return_value=None)
    type(connection)._probe_connection = PropertyMock(return_value=False)
    rest = SnowflakeRestful(
        host="testaccount.snowflakecomputing.com", port=443, connection=connection
    )
    rest._token = "session_token"
    rest._master_token = "master_token"
    rest._session_token_expires_at = (
        None if expires_in is None else time.monotonic() + expires_in
    )
    rest._post_request = Mock(return_value={"success": True})
    return rest


def test_update_tokens_records_session_token_deadline():
    rest = _rest_with_tokens(None)
    rest.update_tokens("new_session", "new_master", session_validity_in_seconds=3599)
    assert 3500 < rest._session_token_expires_at - time.monotonic() <= 3599

    rest.update_tokens("new_session", "new_master")
    assert rest._session_token_expires_at is None


def test_token_renewal_records_session_token_deadline():
    rest = _rest_with_tokens(None)
    rest._request_exec = lambda **_: {
        "success": True,
        "data": {
            "sessionToken": "new_session",
            "masterToken": "new_master",
            "validityInSecondsST": 3599,
        },
    }
    del rest._post_request
    rest._renew_session()
    assert 3500 < rest._session_token_expires_at - time.monotonic() <= 3599


def test_request_renews_session_token_about_to_expire():
    rest = _rest_with_tokens(expires_in=SESSION_TOKEN_RENEWAL_MARGIN_SECONDS - 1)
    calls = []
    rest._renew_session = Mock(side_effect=lambda: calls.append("renew"))
    rest._post_request.side_effect = lambda *a, **k: calls.append("post") or {}

    rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    assert calls == ["renew", "post"]


def test_request_does_not_renew_valid_session_token():
    rest = _rest_with_tokens(expires_in=SESSION_TOKEN_RENEWAL_MARGIN_SECONDS + 600)
    rest._renew_session = Mock()

    rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    rest._renew_session.assert_not_called()
    rest._post_request.assert_called_once()


def test_request_does_not_renew_without_known_deadline():
    rest = _rest_with_tokens(expires_in=None)
    rest._renew_session = Mock()

    rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    rest._renew_session.assert_not_called()


def test_failed_proactive_renewal_still_sends_request():
    rest = _rest_with_tokens(expires_in=0)
    rest._renew_session = Mock(side_effect=RuntimeError("renewal failed"))

    rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    rest._renew_session.assert_called_once()
    rest._post_request.assert_called_once()

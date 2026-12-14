#!/usr/bin/env python
#
# Copyright (c) 2012-2023 Snowflake Computing Inc. All rights reserved.
#

from __future__ import annotations

import logging
import time
from test.unit.aio.mock_utils import mock_connection
from unittest.mock import AsyncMock, Mock, PropertyMock

from snowflake.connector.aio._network import SnowflakeRestful
from snowflake.connector.network import SESSION_TOKEN_RENEWAL_MARGIN_SECONDS


async def test_renew_session():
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
    async def fake_request_exec(**_):
        return {
            "success": True,
            "data": {
                "sessionToken": NEW_SESSION_TOKEN,
                "masterToken": NEW_MASTER_TOKEN,
            },
        }

    rest._request_exec = fake_request_exec

    await rest._renew_session()
    assert not rest._connection.errorhandler.called  # no error
    assert rest.master_token == NEW_MASTER_TOKEN
    assert rest.token == NEW_SESSION_TOKEN

    # inject a fake method (failure)
    async def fake_request_exec(**_):
        return {"success": False, "message": "failed to renew session", "code": 987654}

    rest._request_exec = fake_request_exec

    await rest._renew_session()
    assert rest._connection.errorhandler.called  # error

    # no master token
    del rest._master_token
    await rest._renew_session()
    assert rest._connection.errorhandler.called  # error


async def test_mask_token_when_renew_session(caplog):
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
    async def fake_request_exec(**_):
        return {
            "success": True,
            "data": {
                "sessionToken": NEW_SESSION_TOKEN,
                "masterToken": NEW_MASTER_TOKEN,
            },
        }

    rest._request_exec = fake_request_exec

    # no secrets recorded when renew succeed
    await rest._renew_session()
    assert "new_session_token" not in caplog.text
    assert "new_master_token" not in caplog.text
    assert "old_session_token" not in caplog.text
    assert "old_master_token" not in caplog.text

    async def fake_request_exec(**_):
        return {"success": False, "message": "failed to renew session", "code": 987654}

    rest._request_exec = fake_request_exec

    # no secrets recorded when renew failed
    await rest._renew_session()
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
    rest._post_request = AsyncMock(return_value={"success": True})
    return rest


async def test_token_renewal_records_session_token_deadline():
    rest = _rest_with_tokens(None)

    async def fake_request_exec(**_):
        return {
            "success": True,
            "data": {
                "sessionToken": "new_session",
                "masterToken": "new_master",
                "validityInSecondsST": 3599,
            },
        }

    rest._request_exec = fake_request_exec
    del rest._post_request
    await rest._renew_session()
    assert 3500 < rest._session_token_expires_at - time.monotonic() <= 3599


async def test_request_renews_session_token_about_to_expire():
    rest = _rest_with_tokens(expires_in=SESSION_TOKEN_RENEWAL_MARGIN_SECONDS - 1)
    calls = []

    async def renew():
        calls.append("renew")

    async def post(*_, **__):
        calls.append("post")
        return {}

    rest._renew_session = renew
    rest._post_request = post

    await rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    assert calls == ["renew", "post"]


async def test_request_does_not_renew_valid_session_token():
    rest = _rest_with_tokens(expires_in=SESSION_TOKEN_RENEWAL_MARGIN_SECONDS + 600)
    rest._renew_session = AsyncMock()

    await rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    rest._renew_session.assert_not_called()
    rest._post_request.assert_awaited_once()


async def test_failed_proactive_renewal_still_sends_request():
    rest = _rest_with_tokens(expires_in=0)
    rest._renew_session = AsyncMock(side_effect=RuntimeError("renewal failed"))

    await rest.request("/queries/v1/query-request", {"sqlText": "select 1"})

    rest._renew_session.assert_awaited_once()
    rest._post_request.assert_awaited_once()

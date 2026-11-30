"""The HTTP client must not write request URLs to the log: the TMDB and OMDb
keys are sent in the query string."""

import logging

import httpx
import pytest

import utils.logging as app_logging


def test_http_client_loggers_only_report_warnings_and_up():
    for name in app_logging.QUIET_HTTP_LOGGERS:
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING, name


@pytest.mark.asyncio
async def test_a_request_with_a_key_in_its_url_leaves_no_log_record(caplog):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    with caplog.at_level(logging.DEBUG, logger="root"):
        # at_level lowers the root logger only; the client's own loggers keep their level.
        async with httpx.AsyncClient(transport=transport, base_url="https://example.invalid") as client:
            await client.get("/3/tv/1", params={"api_key": "placeholder-key"})

    assert not [r for r in caplog.records if "placeholder-key" in r.getMessage()]

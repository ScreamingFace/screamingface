"""Public chat responses for a run that exhausted the output budget (OME-2226)."""

import pytest
from _chat_app import body, chat_app, ended, post
from _chat_stream import data_payloads, stream_body


@pytest.mark.asyncio
async def test_output_budget_error_is_actionable_on_both_chat_transports() -> None:
    failed = ended("failed", "model_token_cap", permanent=True, message="private diagnostic text")
    plain = await post(chat_app(failed).app, body())
    streamed = await post(chat_app(failed).app, stream_body())

    assert plain.status_code == 422
    assert plain.headers["x-should-retry"] == "false"
    error = plain.json()["error"]
    assert error["code"] == "model_token_cap"
    assert "max_tokens in the model step of your recipe" in error["message"]
    assert "private diagnostic text" not in error["message"]
    assert streamed.status_code == 200
    (event,) = [p for p in data_payloads(streamed.content) if isinstance(p, dict) and "error" in p]
    assert event["error"]["code"] == error["code"]
    assert event["error"]["message"] == error["message"]
    assert event["error"]["should_retry"] is False

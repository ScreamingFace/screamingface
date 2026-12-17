"""The chat reply exposes the Final Step's reasoning text (OME-2160).

FEATURE: the Engine sends the whole reasoning in the first delta of the stream; the SDK reads it
into `ChatDelta.reasoning` and `ChatMessage.reasoning`.

INVARIANT: the SDK never sends the reasoning back: a reply message appended to the next request
keeps the OpenAI wire form (role, content, tool calls, refusal).
INVARIANT: a reply with no reasoning keeps its `to_dict` keys, so no existing reader changes.

STORY: a researcher reads `reply.choices[0].message.reasoning` next to the answer, then asks a
follow-up question without paying to send that reasoning to the model again.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from _chat_engine import answers, recording_client, sent_body, sse
from _chat_frames import engine_stream, wire

from screamingface.errors import ExecutionError

MODEL = "openrouter/moonshotai/kimi-k2.6"
MESSAGES = [
    {"role": "user", "content": "A square is cut along both diagonals. How many triangles?"}
]
THINKING = "We need to parse the problem: two diagonals cross at the centre, giving four triangles."


def _reply(first_delta: dict[str, Any]) -> httpx.Response:
    return sse(wire(engine_stream(first_delta, "stop")))


def test_the_reply_message_carries_the_reasoning() -> None:
    requests: list[httpx.Request] = []
    delta = {"role": "assistant", "reasoning": THINKING, "content": "4"}
    with recording_client(answers(_reply(delta)), requests) as client:
        reply = client.chat.completions.create(model=MODEL, messages=MESSAGES)

    message = reply.choices[0].message
    assert message.content == "4"
    assert message.reasoning == THINKING
    assert message.to_dict()["reasoning"] == THINKING


def test_a_reply_with_no_reasoning_has_none_and_keeps_its_dict_keys() -> None:
    """An older Engine (or a model that sent none) gives None, and the dict gains no key."""
    requests: list[httpx.Request] = []
    with recording_client(answers(_reply({"role": "assistant", "content": "4"})), requests) as c:
        reply = c.chat.completions.create(model=MODEL, messages=MESSAGES)

    message = reply.choices[0].message
    assert message.reasoning is None
    assert message.to_dict() == {
        "role": "assistant",
        "content": "4",
        "tool_calls": None,
        "refusal": None,
    }


def test_the_streamed_delta_carries_the_reasoning() -> None:
    requests: list[httpx.Request] = []
    delta = {"role": "assistant", "reasoning": THINKING, "content": "4"}
    with recording_client(answers(_reply(delta)), requests) as client:
        chunks = list(client.chat.completions.create(model=MODEL, messages=MESSAGES, stream=True))

    deltas = [chunk.choices[0].delta for chunk in chunks if chunk.choices]
    assert deltas[0].reasoning == THINKING
    assert deltas[0].to_dict()["reasoning"] == THINKING
    assert all(later.reasoning is None for later in deltas[1:])


def test_reasoning_in_two_deltas_is_a_wrong_stream() -> None:
    """The Engine sends the whole reasoning once; a second piece is a wrong shape (as content)."""
    payloads = engine_stream({"role": "assistant", "reasoning": "a", "content": "4"}, "stop")
    payloads[1]["choices"][0]["delta"] = {"reasoning": "b"}
    requests: list[httpx.Request] = []
    with (
        recording_client(answers(sse(wire(payloads))), requests) as client,
        pytest.raises(ExecutionError, match="wrong form") as caught,
    ):
        client.chat.completions.create(model=MODEL, messages=MESSAGES)

    assert "wrong reasoning delta" in str(caught.value.__cause__)


def test_the_reasoning_is_not_sent_back_on_the_next_turn() -> None:
    """The follow-up request carries the reply's role and content only: the reasoning would be
    billed again as prompt tokens."""
    requests: list[httpx.Request] = []
    delta = {"role": "assistant", "reasoning": THINKING, "content": "4"}
    follow_up = {"role": "user", "content": "And with three cuts?"}
    second_reply = _reply({"role": "assistant", "content": "6"})
    with recording_client(answers(_reply(delta), second_reply), requests) as client:
        first = client.chat.completions.create(model=MODEL, messages=MESSAGES)
        client.chat.completions.create(
            model=MODEL, messages=[*MESSAGES, first.choices[0].message, follow_up]
        )

    assert sent_body(requests[1])["messages"] == [
        MESSAGES[0],
        {"role": "assistant", "content": "4"},
        follow_up,
    ]

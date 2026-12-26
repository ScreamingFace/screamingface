"""POST /v1/chat/completions with a standalone Router root (B1, without tools).

FEATURE: Engine chat runs a compiled `sf.Router` sent as the chat model.
STORY: as an SDK or OpenAI-client user of an Engine that advertises `router-v1`, my Router
Candidate is scheduled exactly as I sent it; while `router-v1` is not advertised (dormant, or
withdrawn after an endpoint was handed out) the same request is refused before any work.
INVARIANT: each Router refusal is a 400 before the chat-input write: no blob, no run, no catalogue
lookup and no provider call; ordinary chat does not depend on `router-v1`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import pytest
from _chat_app import (
    ChatApp,
    Script,
    answered,
    body,
    chat_app,
    chat_result,
    ended,
    error,
    post,
)
from _chat_stream import data_payloads
from router_chat_support import (
    BLOCKS,
    SPOOFS,
    canonical,
    loop_inside,
    nested_dynamic,
    nested_in_block,
    no_definition,
    sibling_router,
)

from screamingface_engine.chat.recipe import one_model_recipe
from screamingface_engine.config import ROUTER_CAPABILITY_ID, ROUTER_PLACEMENT_CAPABILITY_ID
from screamingface_engine.rest.chat_body import MAX_MODEL_CHARS

pytestmark = pytest.mark.asyncio

_ON = (ROUTER_CAPABILITY_ID,)
# A Model subset or Vote root carries C19 marks, so it needs `router-placement-v1` too (C12).
_MARKED_ON = (ROUTER_CAPABILITY_ID, ROUTER_PLACEMENT_CAPABILITY_ID)
_TOOL = {"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}


def _advertise(ca: ChatApp, capabilities: Iterable[str]) -> None:
    """The App's settings with `advertised_capabilities` replaced; each request reads them."""
    settings = ca.app.state.settings
    update = {"advertised_capabilities": list(capabilities)}
    ca.app.state.settings = settings.model_copy(update=update)


def _app(script: Script | None = None, *, capabilities: Iterable[str] = _ON) -> ChatApp:
    ca = chat_app(answered() if script is None else script)
    _advertise(ca, capabilities)
    return ca


def _work(ca: ChatApp) -> tuple[int, int, int]:
    """Runs scheduled, chat inputs stored and catalogue lookups made so far."""
    lookups = 0 if ca.source is None else len(ca.source.calls)
    return len(ca.runner.attempted), len(ca.objects.objects), lookups


async def _refused(ca: ChatApp, model: str, code: str, **extra: Any) -> None:
    response = await post(ca.app, body(model=model, **extra))
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/json")
    assert (error(response)["code"], error(response)["param"]) == (code, "model")
    assert error(response)["message"]
    assert response.headers["x-should-retry"] == "false"
    assert _work(ca) == (0, 0, 0)


@pytest.mark.parametrize("shape", list(BLOCKS))
async def test_an_advertised_engine_schedules_the_router_root_as_sent(shape: str) -> None:
    ca = _app(capabilities=_ON if shape.startswith("one-") else _MARKED_ON)
    model = canonical(shape)

    response = await post(ca.app, body(model=model))

    assert response.status_code == 200
    data = response.json()
    assert data["choices"][0]["message"]["content"] == "Paris"
    assert data["screamingface"]["status"] == "answered"
    assert [run["url4"] for run in ca.runner.scheduled] == [model]
    assert ca.source is not None and ca.source.calls == []


async def test_a_router_root_streams_to_done() -> None:
    ca = _app(capabilities=_MARKED_ON)
    model = canonical("vote-gb-two")

    response = await post(ca.app, body(model=model, stream=True))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    payloads = data_payloads(response.content)
    assert payloads[-1] == "[DONE]"
    assert any(
        isinstance(p, dict) and p["choices"] and p["choices"][0]["delta"].get("content") == "Paris"
        for p in payloads
    )
    assert [run["url4"] for run in ca.runner.scheduled] == [model]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("capabilities", [(), ("classify-frozen-copy-v1",)])
@pytest.mark.parametrize("shape", ["one-llm", "subset-ga-all", "vote-gb-two"])
async def test_without_router_v1_a_router_root_is_not_supported(
    shape: str, capabilities: tuple[str, ...], stream: bool
) -> None:
    """Dormant `[]` fences the root; a stream request is refused as JSON before the stream."""

    ca = _app(capabilities=capabilities)

    await _refused(ca, canonical(shape), "recipe_not_supported", stream=stream)


async def test_withdrawal_refuses_a_router_root_that_ran_before() -> None:
    """A stale endpoint snapshot cannot bypass the Engine's current capabilities (C12 rollback)."""

    ca = _app(capabilities=_MARKED_ON)
    model = canonical("vote-gb-two")
    assert (await post(ca.app, body(model=model))).status_code == 200
    _advertise(ca, [])

    response = await post(ca.app, body(model=model))

    assert response.status_code == 400
    assert error(response)["code"] == "recipe_not_supported"
    assert len(ca.runner.attempted) == 1


@pytest.mark.parametrize("model", ["prov/a", one_model_recipe("prov/a")])
async def test_a_dormant_engine_still_runs_ordinary_chat(model: str) -> None:
    ca = _app(capabilities=())

    response = await post(ca.app, body(model=model))

    assert response.status_code == 200
    assert [run["url4"] for run in ca.runner.scheduled] == [one_model_recipe("prov/a")]


@pytest.mark.parametrize("capabilities", [_ON, ()])
@pytest.mark.parametrize("spoof", list(SPOOFS))
async def test_a_spoofed_router_block_is_invalid(spoof: str, capabilities: tuple[str, ...]) -> None:
    """The block's form is checked first, so a spoof is invalid whether or not router-v1 is on."""

    await _refused(_app(capabilities=capabilities), SPOOFS[spoof](), "recipe_invalid")


async def test_a_router_without_a_definition_is_invalid() -> None:
    await _refused(_app(), no_definition(), "recipe_invalid")


async def test_a_router_set_that_c9_refuses_is_invalid() -> None:
    """A canonical root whose nested Router has a dynamic ADMIT: the C9 scan refuses the set."""

    await _refused(_app(), nested_dynamic(), "recipe_invalid")


@pytest.mark.parametrize("build_text", [nested_in_block, sibling_router])
async def test_a_second_router_in_a_router_root_is_not_supported(
    build_text: Callable[[], str],
) -> None:
    await _refused(_app(), build_text(), "recipe_not_supported")


async def test_a_corrective_loop_inside_a_router_is_not_supported() -> None:
    await _refused(_app(), loop_inside("subset-ga-all"), "recipe_not_supported")


async def test_tools_with_a_router_root_are_not_available() -> None:
    """TC-S23 tools-off stays first: the body is refused before the recipe is read."""

    ca = _app()

    response = await post(ca.app, body(model=canonical("vote-gb-two"), tools=[_TOOL], stream=True))

    assert response.status_code == 400
    assert error(response)["code"] == "tools_not_available"
    assert _work(ca) == (0, 0, 0)


async def test_a_router_root_over_the_model_limit_is_too_large() -> None:
    model = canonical("one-fixed").replace("Which integral", "x" * MAX_MODEL_CHARS)
    ca = _app()

    response = await post(ca.app, body(model=model))

    assert response.status_code == 413
    assert error(response)["code"] == "request_too_large"
    assert _work(ca) == (0, 0, 0)


async def test_an_abstained_router_answers_with_its_reason() -> None:
    result = chat_result(status="abstained", content="", abstain_reason="no_selection")
    ca = _app(answered(result))

    response = await post(ca.app, body(model=canonical("one-llm")))

    assert response.status_code == 200
    data = response.json()
    assert data["choices"][0]["message"]["content"] == ""
    assert (data["screamingface"]["status"], data["screamingface"]["abstain_reason"]) == (
        "abstained",
        "no_selection",
    )


@pytest.mark.parametrize(
    ("code", "status"), [("quorum_not_met", 502), ("fail_closed", 422), ("router_invalid", 502)]
)
async def test_a_failed_router_run_maps_like_any_run(code: str, status: int) -> None:
    """A Router run's terminal error takes the existing chat mapping; worker codes are scrubbed."""

    ca = _app(ended("failed", code, permanent=True), capabilities=_MARKED_ON)

    response = await post(ca.app, body(model=canonical("vote-gb-two")))

    assert response.status_code == status
    expected = "internal_error" if code == "router_invalid" else code
    assert error(response)["code"] == expected
    assert response.headers["x-should-retry"] == "false"
    assert len(ca.runner.attempted) == 1

"""A Run with an optional Router member, from ``POST /runs`` across a rollout and a withdrawal.

FEATURE: Router Recipe extension (C12, C19). The member stands in its Fusion as a marked source, so
its message needs a worker that knows the mark, and its Run needs the placement capability.
STORY: as an operator, I roll the workers before the App and later withdraw placement. A marked Run
that still reaches an older worker ends in a named refusal with no call made; one already accepted
finishes with its answer; a new one is refused before anything starts.
WHY the workers first: the fence reads the start's text and errs toward refusing, so an older worker
also refuses an ordinary recipe linked as a Candidate. It runs one that names no recipe address.

INVARIANT: the version fence is the worker's and the capability check is ``POST /runs``'s. Neither
stands in for the other, and nothing between them asks again.

Scope: one process, with an older worker played by the versions it supports. Two released builds, a
broker and a rolling deployment are the hosted rollout check's.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from router_admission_starts import BLOCK, MARK, PROTOCOL, member, rooted
from routing_support import CHAT_PATH, CLASSIFICATIONS_PATH, MODELS, PUBLIC, chat_answer
from run_create_chain_support import Chain, Ending, open_chain
from run_registry_support import open_registry
from test_router_spec_version_fence import OLD_MAJORS

from screamingface_engine import job_env
from screamingface_engine.benchmarks.definition import link_candidate
from screamingface_engine.runner_queue import decode_message
from url4.streaming.protocol import TerminatedEvent

pytestmark = pytest.mark.asyncio

CALL = f"/{PUBLIC}('hi')!'go'"
MEMBER = (
    f"(router_1_block:0.0:{BLOCK}, router_1_member:0.0:{member()})!'$router_1_member'"
    f";optional;{MARK}"
)
PANEL = f"(*member_1:1.0:{MEMBER}, member_2:1.0:{CALL})!'';quorum=2"
FUSION = f"(panel_1:0.0:{PANEL}, writer_1:0.0:/{PUBLIC}('$panel_1')!'go')!'$writer_1'"

# Each recipe is the Candidate of one Case, as a benchmark's start links it.
ORDINARY = link_candidate(CALL, PROTOCOL)
MARKED = link_candidate(FUSION, PROTOCOL)
"""A Fusion of an optional Router member and one model, whose panel the default model reads."""
ROOT = link_candidate(rooted(), PROTOCOL)
MEMBER_ANSWER = f"answer from {MODELS['code']}"
MODEL_ANSWER = f"answer from {PUBLIC}"
WRITTEN = "written from the panel"
MARKED_CHATS = sorted([MODELS["code"], PUBLIC, PUBLIC])
"""The Router's branch, the other member and the synthesizer, once each."""

SUCCEEDED = Ending("succeeded", None, "complete")
PLACEMENT = ("router-v1", "router-placement-v1")
MISSING = "engine_capability_missing"
WITHDRAWN = pytest.mark.parametrize(
    "left", [("router-v1",), ()], ids=["placement-withdrawn", "every-id-withdrawn"]
)


def _reads_the_panel(request: str) -> bool:
    return MEMBER_ANSWER in request and MODEL_ANSWER in request


def _default_model(request: httpx.Request) -> dict[str, Any]:
    """The default model is a member and the synthesizer: only the latter's request reads both
    members' answers, and only it is answered ``WRITTEN``."""
    reply = chat_answer(PUBLIC)
    if _reads_the_panel(request.content.decode()):
        reply["choices"][0]["message"]["content"] = WRITTEN
    return reply


@pytest_asyncio.fixture
async def chain(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Chain]:
    request.param = "sqlite"
    async for registry in open_registry(request, tmp_path):
        async with open_chain(registry, tmp_path, monkeypatch) as opened:
            opened.advertise(*PLACEMENT)
            opened.gateway.script[CHAT_PATH, PUBLIC] = _default_model
            yield opened


@pytest.fixture
def old_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The message versions every worker released before the fence supports."""
    monkeypatch.setattr(job_env, "SUPPORTED_SPEC_MAJORS", OLD_MAJORS)


def _assert_fused(chain: Chain, run_id: str) -> None:
    """The marked recipe ran whole, once, and the stored answer is its synthesizer's."""
    assert chain.answer(run_id) == WRITTEN
    assert len(chain.gateway.posts(CLASSIFICATIONS_PATH)) == 1
    assert chain.chats() == MARKED_CHATS
    joined = [body for body in chain.gateway.posts(CHAT_PATH) if _reads_the_panel(str(body))]
    assert [body["model"] for body in joined] == [PUBLIC]


async def _assert_refused(chain: Chain, client_key: str, url4: str) -> None:
    """``POST /runs`` refuses it, and neither the refusal nor a later driver pass does more."""
    before = await chain.effects()

    resp = await chain.post(client_key, url4)
    await chain.drive()

    assert (resp.status_code, resp.json()["code"]) == (422, MISSING)
    assert await chain.effects() == before


# --- the version fence ----------------------------------------------------------------------------


@pytest.mark.usefixtures("old_worker")
@pytest.mark.parametrize("url4", [MARKED, ORDINARY], ids=["marked", "ordinary-candidate"])
async def test_an_older_worker_refuses_an_accepted_candidate_with_no_call_made(
    chain: Chain, url4: str
) -> None:
    run_id = await chain.accepted("candidate", url4)
    message = await chain.queued()
    env = decode_message(message)
    assert (env[job_env.EXPRESSION], env[job_env.SPEC_VERSION]) == (url4, "4")

    delivery = await chain.deliver(message)

    ending = await chain.ended(run_id)
    assert (ending.candidate, ending.error_code) == ("failed", "unsupported_spec_version")
    last = await chain.frames.last_frame(env[job_env.TOPIC])
    assert isinstance(last, TerminatedEvent) and last.data.error is not None
    assert (last.data.status, last.data.error.code) == ("failed", "unsupported_spec_version")
    assert delivery.acks == 1
    assert chain.launched == []
    assert chain.gateway.calls() == []


@pytest.mark.usefixtures("old_worker")
async def test_the_same_older_worker_runs_a_start_that_names_no_recipe_address(
    chain: Chain,
) -> None:
    run_id = await chain.accepted("ordinary", CALL)
    message = await chain.queued()
    assert decode_message(message)[job_env.SPEC_VERSION] == "3"

    await chain.deliver(message)

    assert await chain.ended(run_id) == SUCCEEDED
    assert chain.result(run_id) == MODEL_ANSWER
    assert (len(chain.launched), chain.chats()) == (1, [PUBLIC])


async def test_a_current_worker_runs_the_same_marked_run(chain: Chain) -> None:
    run_id = await chain.accepted("marked", MARKED)

    assert await chain.finish(run_id) == SUCCEEDED

    assert len(chain.launched) == 1
    _assert_fused(chain, run_id)


# --- withdrawal: what was accepted ----------------------------------------------------------------


@WITHDRAWN
async def test_a_marked_run_no_driver_had_started_finishes_after_the_withdrawal(
    chain: Chain, left: tuple[str, ...]
) -> None:
    # INVARIANT: the driver starts what was accepted; it reads no capability of its own.
    run_id = await chain.accepted("marked", MARKED)

    chain.advertise(*left)

    assert await chain.finish(run_id) == SUCCEEDED
    _assert_fused(chain, run_id)
    await _assert_refused(chain, "fresh", MARKED)


@WITHDRAWN
async def test_a_queued_marked_run_finishes_after_the_withdrawal(
    chain: Chain, left: tuple[str, ...]
) -> None:
    run_id = await chain.accepted("marked", MARKED)
    message = await chain.queued()

    chain.advertise(*left)
    await chain.deliver(message)

    assert await chain.ended(run_id) == SUCCEEDED
    _assert_fused(chain, run_id)
    await _assert_refused(chain, "fresh", MARKED)


@WITHDRAWN
async def test_a_running_marked_run_finishes_after_the_withdrawal(
    chain: Chain, left: tuple[str, ...]
) -> None:
    run_id = await chain.accepted("marked", MARKED)
    message = await chain.queued()
    chain.gateway.held_open = True
    running = asyncio.create_task(chain.deliver(message))
    await chain.classifying(run_id, running)
    assert MODELS["code"] not in chain.chats()

    chain.advertise(*left)
    chain.gateway.resume.set()
    await running

    assert await chain.ended(run_id) == SUCCEEDED
    _assert_fused(chain, run_id)
    await _assert_refused(chain, "fresh", MARKED)


# --- withdrawal: what comes next ------------------------------------------------------------------


@WITHDRAWN
async def test_a_fresh_marked_run_is_refused_and_an_ordinary_one_still_runs(
    chain: Chain, left: tuple[str, ...]
) -> None:
    chain.advertise(*left)

    await _assert_refused(chain, "fresh", MARKED)
    ordinary = await chain.accepted("ordinary", ORDINARY)

    assert await chain.finish(ordinary) == SUCCEEDED
    assert chain.answer(ordinary) == MODEL_ANSWER
    assert (len(chain.launched), chain.chats()) == (1, [PUBLIC])


async def test_withdrawing_placement_alone_still_runs_a_root_router(chain: Chain) -> None:
    chain.advertise("router-v1")
    run_id = await chain.accepted("root", ROOT)

    assert await chain.finish(run_id) == SUCCEEDED
    assert chain.answer(run_id) == MEMBER_ANSWER
    assert chain.chats() == [MODELS["code"]]


async def test_withdrawing_every_id_refuses_a_root_router_too(chain: Chain) -> None:
    chain.advertise()

    await _assert_refused(chain, "root", ROOT)

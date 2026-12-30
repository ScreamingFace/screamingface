"""POST /v1/chat/completions and each Router that a recipe runs, or can run (C12, C18, C19).

FEATURE: Router placement. The chat route takes URL4 from any caller, so it reads a recipe that can
hold a Router or a C19 mark as `POST /runs` does, and refuses it before any work.
STORY: as an operator who withdraws `router-placement-v1` alone, I stop each new chat that needs it,
while a `select="one"` Router root still runs on `router-v1`.
INVARIANT: a refusal leaves no run, no stored input and no catalogue lookup; an ordinary recipe is
never scanned.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import pytest
from _chat_app import ChatApp, answered, body, chat_app, error, post
from router_admission_starts import (
    BLOCK,
    MARKED_CALL,
    MARKED_FUSION,
    MEMBER,
    OPEN,
    ORDINARY,
    inline,
    second,
)
from router_admission_support import NEITHER, PLACED, UNREADABLE
from router_chat_support import canonical, no_definition

from screamingface_engine.chat.recipe import RecipeRefusal, check_recipe, one_model_recipe
from screamingface_engine.config import ROUTER_CAPABILITY_ID, ROUTER_PLACEMENT_CAPABILITY_ID
from screamingface_engine.rest.chat_errors import ChatError
from screamingface_engine.rest.chat_model import ModelLookupCache, recipe_for
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_admission import RouterUse, read_start

pytestmark = pytest.mark.asyncio

_ROOT_ONLY = (ROUTER_CAPABILITY_ID,)
_PLACEMENT_ONLY = (ROUTER_PLACEMENT_CAPABILITY_ID,)
_BOTH = (ROUTER_CAPABILITY_ID, ROUTER_PLACEMENT_CAPABILITY_ID)
_EACH = pytest.mark.parametrize("capabilities", [(), _ROOT_ONLY, _BOTH], ids=["none", "v1", "both"])
_STREAM = pytest.mark.parametrize("stream", [False, True])
_MARKED_ROOTS = ("subset-ga-all", "subset-gd-default", "vote-gb-two")
_MODEL = "model_1:0.0:/prov/a($input)!''"
_DATA = Path(__file__).parent / "data"


def _beside(source: str, *, final: str = "model_1") -> str:
    """A recipe whose final step is a Model's, with one more ``source``."""
    return f"({_MODEL}, {source})!'${final}'"


# WHY an unquoted `$`: C9 refuses an ADMIT whose definition only the run knows.
_SPEC = BLOCK[BLOCK.index("!'{") : BLOCK.index("}'", BLOCK.index("!'{")) + 2]

NOT_ROOT: dict[str, str] = {
    "beside a Model": _beside(f"router_1_block:0.0:{BLOCK}"),
    "Fusion member": _beside(
        f"router_1_block:0.0:{BLOCK}, {MEMBER}, synthesis_1:0.0:/prov/a($model_1 $m)!'join'",
        final="synthesis_1",
    ),
    "Pipeline stage": f"(router_1_block:0.0:{BLOCK}, model_1:0.0:/prov/a($router_1_block)!'')"
    "!'$model_1'",
    "two Routers": _beside(f"router_1_block:0.0:{BLOCK}, router_2_block:0.0:{second()}"),
    "nested in a group": _beside(f"g:0.0:(router_1_block:0.0:{BLOCK})!'$router_1_block'"),
    "inline answer": f"(model_1:0.0:{inline()})!'$model_1'",
}
"""Recipes that declare a Router that is not their root: chat never runs one."""

BAD_DEFINITION: dict[str, str] = {
    "definition only the run knows": _beside(
        f"router_1_block:0.0:{BLOCK.replace(_SPEC, '!$question')}"
    ),
    "no definition": no_definition().replace(")!'$router_1_block'", f", {_MODEL})!'$model_1'"),
}

CAN_RUN_ONE: dict[str, str] = {
    "step with no Router": _beside(f"x:0.0:{OPEN}"),
    "mark": _beside(f"x:0.0:{MARKED_FUSION}"),
    "mark in a call's context": _beside(f"x:0.0:{MARKED_CALL}"),
    "address from parts": _beside(
        "p:0.0:'ensem', q:0.0:'ble', r:0.0:'router', x:0.0:/$p$q/$r/v1/open?q=%28x%29%21%27c1%27"
    ),
    "address from an answer": _beside("x:0.0:/$model_1/v1/open?q=%28x%29%21%27c1%27"),
    "call of the node's own address": _beside("x:0.0:/v1('x')!'go'"),
    "recipe that a Model writes": _beside("x:0.0:/benchmarks/candidate('x')!'$model_1'"),
}
"""Recipes that declare no Router, and run a mark or can run a Router that only the run knows."""

MALFORMED: dict[str, str] = {
    "iteration body": _beside("x:0.0:$model_1*(a:0.0:b:0.0:c)!'$a'"),
    "iteration body in another one": _beside(
        "x:0.0:$model_1*(y:0.0:$item*(a:0.0:b:0.0:c)!'$a')!'$y'"
    ),
    "Candidate": _beside("x:0.0:/benchmarks/candidate('x')!'(a:1.0:'"),
}

ORDINARY_RECIPES: dict[str, str] = {
    "one Model": one_model_recipe("prov/a"),
    "Pipeline": (_DATA / "gate_contract/skip_writer.url4").read_text().strip(),
    "Fusion": (_DATA / "combine_contract/two_reducers_candidate.url4").read_text().strip(),
    "Gate": (_DATA / "combine_contract/gate_judge_vote_candidate.url4").read_text().strip(),
    "route a source completes": _beside("p:0.0:'7', x:0.0:/data/$p"),
}


class _Pool(ScanPool):
    """The App's scan pool, with a count of the scans it was asked for."""

    def __init__(self) -> None:
        super().__init__(1)
        self.asked = 0

    async def run[T](self, scan: Callable[[], T]) -> T:
        self.asked += 1
        return await super().run(scan)

    def fill(self) -> None:
        """Take the one slot, as a long scan of another request does."""
        self._busy = self._slots


def _advertise(ca: ChatApp, capabilities: Iterable[str]) -> None:
    update = {"advertised_capabilities": list(capabilities)}
    ca.app.state.settings = ca.app.state.settings.model_copy(update=update)


def _app(capabilities: Iterable[str]) -> tuple[ChatApp, _Pool]:
    ca, pool = chat_app(answered()), _Pool()
    ca.app.state.prepared_scan = pool
    _advertise(ca, capabilities)
    return ca, pool


def _work(ca: ChatApp) -> tuple[int, int, int]:
    """Runs scheduled, chat inputs stored and catalogue lookups made so far."""
    lookups = 0 if ca.source is None else len(ca.source.calls)
    return len(ca.runner.attempted), len(ca.objects.objects), lookups


async def _refused(ca: ChatApp, model: str, code: str, **extra: Any) -> str:
    """Send ``model`` and check that it is refused with ``code`` before any work; its message."""
    before = _work(ca)
    response = await post(ca.app, body(model=model, **extra))
    assert (response.status_code, error(response)["code"]) == (400, code)
    assert error(response)["param"] == "model"
    assert response.headers["x-should-retry"] == "false"
    assert "retry-after" not in response.headers
    assert _work(ca) == before
    return error(response)["message"]


async def _runs(ca: ChatApp, model: str) -> None:
    response = await post(ca.app, body(model=model))
    assert response.status_code == 200, response.text
    assert ca.runner.scheduled[-1]["url4"] == model


@_STREAM
@pytest.mark.parametrize("capabilities", [_ROOT_ONLY, _PLACEMENT_ONLY], ids=["v1", "placement"])
@pytest.mark.parametrize("shape", _MARKED_ROOTS)
async def test_a_marked_root_needs_both_capabilities(
    shape: str, capabilities: tuple[str, ...], stream: bool
) -> None:
    ca, _ = _app(capabilities)

    await _refused(ca, canonical(shape), "recipe_not_supported", stream=stream)


@_STREAM
@pytest.mark.parametrize("shape", _MARKED_ROOTS)
async def test_withdrawing_placement_alone_stops_a_marked_root(shape: str, stream: bool) -> None:
    """A caller with a stale list is refused, and a root that needs no placement still runs."""
    ca, _ = _app(_BOTH)
    await _runs(ca, canonical(shape))
    _advertise(ca, _ROOT_ONLY)

    await _refused(ca, canonical(shape), "recipe_not_supported", stream=stream)
    await _runs(ca, canonical("one-llm"))


@_STREAM
async def test_a_select_one_root_does_not_run_on_placement_alone(stream: bool) -> None:
    ca, _ = _app(_PLACEMENT_ONLY)

    await _refused(ca, canonical("one-llm"), "recipe_not_supported", stream=stream)


@_EACH
@pytest.mark.parametrize("place", list(NOT_ROOT))
async def test_a_router_below_the_root_is_never_supported(
    place: str, capabilities: tuple[str, ...]
) -> None:
    ca, _ = _app(capabilities)

    await _refused(ca, NOT_ROOT[place], "recipe_not_supported")


@_EACH
@pytest.mark.parametrize("fault", list(BAD_DEFINITION))
async def test_a_router_below_the_root_with_a_bad_definition_is_invalid(
    fault: str, capabilities: tuple[str, ...]
) -> None:
    ca, _ = _app(capabilities)

    await _refused(ca, BAD_DEFINITION[fault], "recipe_invalid")


@pytest.mark.parametrize("part", list(CAN_RUN_ONE))
async def test_a_recipe_that_can_run_a_router_needs_both_capabilities(part: str) -> None:
    model = CAN_RUN_ONE[part]
    ca, _ = _app(())
    for missing in ((), _ROOT_ONLY, _PLACEMENT_ONLY):
        _advertise(ca, missing)
        await _refused(ca, model, "recipe_not_supported")
    _advertise(ca, _BOTH)

    await _runs(ca, model)


@_EACH
@pytest.mark.parametrize("part", list(MALFORMED))
async def test_a_part_that_cannot_be_read_is_invalid(
    part: str, capabilities: tuple[str, ...]
) -> None:
    ca, _ = _app(capabilities)

    await _refused(ca, MALFORMED[part], "recipe_invalid")


@_STREAM
@pytest.mark.parametrize("model", [canonical("vote-gb-two"), CAN_RUN_ONE["mark"]])
async def test_a_full_scan_pool_is_an_overload_that_a_client_retries(
    model: str, stream: bool
) -> None:
    ca, pool = _app(_BOTH)
    pool.fill()

    response = await post(ca.app, body(model=model, stream=stream))

    assert (response.status_code, error(response)["code"]) == (429, "overloaded")
    assert response.headers["retry-after"] == "1"
    assert response.headers["x-should-retry"] == "true"
    assert _work(ca) == (0, 0, 0)


async def test_a_dormant_engine_refuses_a_root_with_no_scan() -> None:
    ca, pool = _app(())
    pool.fill()

    await _refused(ca, canonical("one-llm"), "recipe_not_supported")
    assert pool.asked == 0


async def test_a_drain_is_answered_before_a_full_scan_pool() -> None:
    ca, pool = _app(_BOTH)
    pool.fill()
    ca.app.state.chat_drain.request()

    response = await post(ca.app, body(model=canonical("vote-gb-two")))

    assert (response.status_code, error(response)["code"]) == (503, "server_restarting")
    assert pool.asked == 0
    assert _work(ca) == (0, 0, 0)


@pytest.mark.parametrize("shape", list(ORDINARY_RECIPES))
async def test_an_ordinary_recipe_is_never_scanned(shape: str) -> None:
    """It runs as sent on a dormant Engine whose scan pool is full."""
    ca, pool = _app(())
    pool.fill()

    await _runs(ca, ORDINARY_RECIPES[shape])
    assert pool.asked == 0


@pytest.mark.parametrize("prompt", ["/ensemble/router/v1/open", ";expand.at_most_one=true", "/v1"])
async def test_a_prompt_that_quotes_a_router_runs_on_a_dormant_engine(prompt: str) -> None:
    ca, pool = _app(())

    await _runs(ca, _beside(f"x:0.0:/prov/a('hi')!'What does {prompt} do?'"))
    assert pool.asked == 1


async def test_a_router_recipe_is_scanned_once() -> None:
    ca, pool = _app(_BOTH)

    await _runs(ca, canonical("vote-gb-two"))
    assert pool.asked == 1


async def _dormant_answer(model: str) -> str | None:
    """The code that a dormant Engine refuses ``model`` with, or None."""
    try:
        await recipe_for(
            model, identity=None, source=None, cache=ModelLookupCache(), traceparent=None
        )
    except ChatError as exc:
        return exc.code
    return None


def _start_use(model: str) -> RouterUse | None:
    """How ``model`` uses Routers as a start of `POST /runs`; None when it cannot be read."""
    try:
        return read_start(model, marked=False, question=False).use
    except RunnerRequestError:
        return None


def _is_chat_recipe(model: str) -> bool:
    try:
        check_recipe(model, with_tools=False)
    except RecipeRefusal:
        return False
    return True


@pytest.mark.parametrize("starts", [PLACED, UNREADABLE, NEITHER], ids=["placed", "bad", "none"])
async def test_chat_refuses_what_a_raw_start_with_no_capability_is_refused(
    starts: dict[str, str],
) -> None:
    """INVARIANT: the test before the scan never lets a start pass that the scan would refuse."""
    recipes = {name: _beside(f"side:0.0:{start}") for name, start in starts.items()}
    read = {name: model for name, model in recipes.items() if _is_chat_recipe(model)}
    assert len(read) > 10

    differs = [
        name
        for name, model in read.items()
        if (await _dormant_answer(model) is None) != (_start_use(model) is RouterUse.NONE)
    ]

    # Chat alone refuses these: a message of the caller becomes a part of the Candidate's recipe.
    says_a_message = {"Candidate that quotes a route", "ordinary data of a Candidate's question"}
    assert set(differs) == says_a_message & starts.keys()


async def test_an_ordinary_start_is_a_side_of_a_chat_recipe() -> None:
    """The corpus test above is about its starts: the recipe around them needs no Router."""
    assert _start_use(_beside(f"side:0.0:{ORDINARY}")) is RouterUse.NONE

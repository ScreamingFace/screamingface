"""The compiler side of the standalone Router Vote: its slice, its catalog read and its requests.

FEATURE: sf.Router, root ``select="all"`` Vote slice (Unit 6, C4, C12 and C15). The compiler
admits only the GB shape: ``sf.Vote()`` or its pinned spelling, a numeric quorum and no default.
The hold sits in the compiler, so a caller that supplies its own operator catalog is refused the
same way. An authored Vote Router asks for the operator catalog; a Model Router and a held Vote
Router do not, so a held shape keeps today's requests exactly. The catalog read, which the Client
caches, stays before the one fresh capability read on the authored paths, sync and async; a url4
replay keeps reading the capabilities first, and a pinned-cache replay, like any Recipe's, reads its
score and the capabilities and no catalog. An inline Vote stays refused before any request.
STORY: as a developer, a Vote Router my Engine fleet cannot run is refused before anything is
sent, and one it can run reads the operator catalog once per Client.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, cast

import httpx
import pytest
from _chat_engine import CHAT_PATH, ok
from _combine_contract import operators_wire
from _inline_router_fixtures import QUESTION, Root, ask
from _router_capability_fixtures import (
    _BENCHMARK,
    BENCHMARK,
    CAPABILITIES,
    ENGINE_URL,
    FROZEN_ID,
    MODELS,
    ROUTER_ID,
    SELECTOR,
    Engine,
    Port,
    Reached,
    document,
)
from _router_fixtures import protocol
from _run_transport import AsyncPlaying
from test_reproduce import COPY
from test_router_capability_chat import _async_call, _sync_call
from test_router_capability_replay import LOOKUP, _lookup, _options

import screamingface as sf
from screamingface._case_views import _operation_entries
from screamingface._evaluation.candidate import compile_candidate, recipes_need_operators
from screamingface._evaluation.operators import Stage, _OperatorCatalog
from screamingface.accounting import _ACCOUNTED_STAGES
from screamingface.case_result import CaseOperation
from screamingface.errors import EngineCapabilityError, PlanningError

OPERATORS = "GET /v1/operators"
CHAT = f"POST {CHAT_PATH}"
SELECTION = "POST /v1/benchmarks/fixture/selection"
SELECT_ALL = 'select="all"'
READY = (ROUTER_ID, "router-placement-v1")
# WHY every rule the shapes below name: a refusal must come from the slice, never a missing rule.
RULES: dict[str, tuple[str, ...]] = {
    "extract": ("last_line", "last_number", "json_field", "regex"),
    "normalize": ("text", "numeric"),
    "reduce": ("mode",),
    "select": ("first_holder",),
}
CATALOG = _OperatorCatalog.from_pinned(
    (cast("Stage", stage), f"{name}@1") for stage, names in RULES.items() for name in names
)


def vote_router(vote: Any = None, **changes: Any) -> sf.Router:
    fields: dict[str, Any] = {
        "classifier": sf.LLMClassifier(SELECTOR, labels=["general", "code"], multi=True),
        "policy": sf.RoutingPolicy(match="exact"),
        "select": "all",
        "candidates": {
            "general": {"model": "provider/general"},
            "code": {"model": "provider/code"},
        },
        "synthesizer": sf.Vote() if vote is None else vote,
        "quorum": 2,
        "name": "triage",
    }
    fields.update(changes)
    return sf.Router(**fields)


def model_router() -> sf.Router:
    return vote_router(synthesizer="provider/general")


HELD = {
    "quorum-all": lambda: vote_router(quorum="all"),
    "numeric-quorum-default": lambda: vote_router(default="provider/general"),
    "all-and-default": lambda: vote_router(quorum="all", default="provider/general"),
    "normalize-none": lambda: vote_router(sf.Vote(normalize=None)),
    "over-last-number": lambda: vote_router(sf.Vote(over="last_number")),
    "over-field": lambda: vote_router(sf.Vote(over="field:answer")),
    "over-extract": lambda: vote_router(sf.Vote(over=sf.Extract("regex", pattern=r"\d+"))),
}


class VoteEngine(Engine):
    """The logging Engine, which also serves the operator catalog (cacheable) and chat."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        entry = f"{request.method} {request.url.path}"
        if entry == OPERATORS:
            self.log.append(entry)
            headers = {"ETag": '"v1"', "Cache-Control": "public, max-age=300, must-revalidate"}
            return httpx.Response(200, json=operators_wire(RULES), headers=headers)
        if entry in (CHAT, SELECTION):
            self.log.append(entry)
            # WHY the echo: the SDK refuses a selection that does not name the asked Case ids.
            selected = httpx.Response(200, json={**_BENCHMARK, "selected_case_ids": [1]})
            return ok(request) if entry == CHAT else selected
        return super().__call__(request)


def _client(engine: Engine) -> sf.Client:
    return sf.Client(
        engine_url=ENGINE_URL,
        http_transport=httpx.MockTransport(engine),
        run_transport=Port(engine.log),
        save_results=False,
    )


def _async_client(engine: Engine) -> sf.AsyncClient:
    return sf.AsyncClient(
        engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine), save_results=False
    )


def _evaluate(
    engine: Engine,
    value: Any,
    *,
    asynchronous: bool,
    times: int = 1,
    served: dict[str, dict[str, object]] | None = None,
    refusal: type[Exception] = Reached,
    match: str | None = None,
    **options: Any,
) -> None:
    """Evaluate ``value`` ``times`` on one Client; each stops with ``refusal``.

    ``Reached`` is the run port's registration; ``served`` is what the Scoreboard holds.
    """

    settings = _options(engine, served or {})
    if asynchronous:

        async def go() -> None:
            port = AsyncPlaying(Port(engine.log))
            async with sf.AsyncClient(**settings, run_transport=port, save_results=False) as sdk:
                for _ in range(times):
                    with pytest.raises(refusal, match=match):
                        await sdk.evaluate(value, progress=False, **options)

        asyncio.run(go())
        return
    with sf.Client(**settings, run_transport=Port(engine.log), save_results=False) as sdk:
        for _ in range(times):
            with pytest.raises(refusal, match=match):
                sdk.evaluate(value, progress=False, **options)


@dataclass(frozen=True, slots=True)
class _Replay:
    """One replay of the stored Vote url4: what is passed, what the Scoreboard serves, its reads."""

    url4: str | None
    options: dict[str, Any]
    served: dict[str, dict[str, object]]
    reads: tuple[str, ...]


def _replay(form: str) -> _Replay:
    """``url4``: the complete url4 replayed; ``capture``: a pinned cache never submitted, named
    with its url4; ``published``: a pinned cache whose score holds the url4."""

    stored = protocol(compile_candidate(vote_router(), operators=CATALOG).url4)
    if form == "url4":
        return _Replay(stored, {}, {}, ())
    if form == "capture":
        return _Replay(None, {"pinned_cache": COPY, "url4": stored}, {}, (LOOKUP,))
    return _Replay(None, {"pinned_cache": COPY}, {LOOKUP: _lookup(stored)}, (LOOKUP,))


def _chat(engine: Engine, value: Any, mode: str, *, asynchronous: bool, times: int = 1) -> None:
    if asynchronous:

        async def go() -> None:
            async with _async_client(engine) as client:
                for _ in range(times):
                    await _async_call(client, value, mode)

        asyncio.run(go())
        return
    with _client(engine) as client:
        for _ in range(times):
            _sync_call(client, value, mode)


_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])


@pytest.mark.parametrize(
    "vote", [sf.Vote(), sf.Vote(over="last_line@1", normalize="text@1")], ids=["bare", "pinned"]
)
def test_the_gb_shape_compiles_with_a_supplied_catalog(vote: sf.Vote) -> None:
    compiled = compile_candidate(vote_router(vote), operators=CATALOG)

    assert compiled.kind == "router"
    assert [op.kind for op in compiled.operations][-2:] == ["combine", "router"]


@pytest.mark.parametrize("shape", sorted(HELD))
def test_a_held_shape_is_refused_by_the_compiler_even_with_a_supplied_catalog(shape: str) -> None:
    with pytest.raises(ValueError, match=SELECT_ALL):
        compile_candidate(HELD[shape](), operators=CATALOG)


@pytest.mark.parametrize("shape", sorted(HELD))
def test_a_held_shape_is_refused_before_the_catalog_is_needed(shape: str) -> None:
    with pytest.raises(ValueError, match=SELECT_ALL):
        compile_candidate(HELD[shape]())


def test_the_gb_shape_needs_the_operator_catalog_to_compile() -> None:
    with pytest.raises(ValueError, match="operator catalog"):
        compile_candidate(vote_router())


def test_operator_discovery_asks_for_the_catalog_only_for_the_gb_shape() -> None:
    assert recipes_need_operators([vote_router()]) is True
    assert recipes_need_operators([vote_router(sf.Vote(over="last_line@1"))]) is True
    assert recipes_need_operators([model_router()]) is False
    assert [shape for shape in sorted(HELD) if recipes_need_operators([HELD[shape]()])] == []


def test_an_inline_vote_is_refused_with_the_recipe_code_before_any_request() -> None:
    engine = Root()

    refused = ask(engine, vote_router(), QUESTION)

    assert type(refused) is PlanningError
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert engine.log == []


@_TWINS
def test_a_cold_evaluation_reads_the_catalog_then_the_capabilities_once(asynchronous: bool) -> None:
    engine = VoteEngine(document(*READY))

    _evaluate(engine, vote_router(), asynchronous=asynchronous, benchmark="fixture")

    assert engine.log[:4] == [BENCHMARK, OPERATORS, CAPABILITIES, MODELS]
    assert (engine.log.count(OPERATORS), engine.log.count(CAPABILITIES)) == (1, 1)
    assert engine.log[-1] == "register"


@_TWINS
def test_a_warm_evaluation_reads_no_catalog_and_one_fresh_capability_document(
    asynchronous: bool,
) -> None:
    engine = VoteEngine(document(*READY), document(*READY))

    _evaluate(engine, vote_router(), asynchronous=asynchronous, times=2, benchmark="fixture")

    second = engine.log[engine.log.index("register") + 1 :]
    assert OPERATORS not in second
    assert (second.count(CAPABILITIES), second[-1]) == (1, "register")


@_TWINS
def test_an_evaluation_on_an_engine_without_the_router_capability_stops_after_its_read(
    asynchronous: bool,
) -> None:
    engine = VoteEngine(document())

    _evaluate(
        engine,
        vote_router(),
        asynchronous=asynchronous,
        refusal=EngineCapabilityError,
        benchmark="fixture",
    )

    assert engine.log == [BENCHMARK, OPERATORS, CAPABILITIES]


@_TWINS
@_MODES
def test_a_cold_chat_call_reads_the_catalog_then_the_capabilities(
    asynchronous: bool, mode: str
) -> None:
    engine = VoteEngine(document(*READY))

    _chat(engine, vote_router(), mode, asynchronous=asynchronous)

    sent = [CHAT] if mode != "endpoint" else []
    assert engine.log == [OPERATORS, CAPABILITIES, *sent]


@_TWINS
@_MODES
def test_a_warm_chat_call_reads_no_catalog_and_one_fresh_capability_document(
    asynchronous: bool, mode: str
) -> None:
    engine = VoteEngine(document(*READY), document(*READY))

    _chat(engine, vote_router(), mode, asynchronous=asynchronous, times=2)

    sent = [CHAT] if mode != "endpoint" else []
    assert engine.log == [OPERATORS, CAPABILITIES, *sent, CAPABILITIES, *sent]


@_TWINS
@_MODES
def test_a_chat_call_on_an_engine_without_the_router_capability_stops_after_its_read(
    asynchronous: bool, mode: str
) -> None:
    engine = VoteEngine(document())

    with pytest.raises(EngineCapabilityError):
        _chat(engine, vote_router(), mode, asynchronous=asynchronous)

    assert engine.log == [OPERATORS, CAPABILITIES]


@_TWINS
def test_a_vote_url4_replay_reads_the_capabilities_before_the_catalog(asynchronous: bool) -> None:
    engine = VoteEngine(document(*READY))

    _evaluate(engine, _replay("url4").url4, asynchronous=asynchronous)

    assert engine.log == [CAPABILITIES, OPERATORS, "register"]


@_TWINS
@pytest.mark.parametrize("form", ["capture", "published"])
def test_a_pinned_cache_vote_replay_reads_its_score_and_the_capabilities_and_no_catalog(
    asynchronous: bool, form: str
) -> None:
    # WHY no catalog: a pinned-cache replay answers from its frozen copy, and the Client checks no
    # operator pin on that path for any Recipe; the slice keeps that unchanged.
    replay = _replay(form)
    engine = VoteEngine(document(*READY, FROZEN_ID))

    _evaluate(
        engine, replay.url4, asynchronous=asynchronous, served=replay.served, **replay.options
    )

    assert engine.log == [*replay.reads, CAPABILITIES, "register"]


@_TWINS
@pytest.mark.parametrize("form", ["url4", "capture", "published"])
def test_a_vote_replay_on_an_engine_without_the_router_capability_stops_after_its_read(
    asynchronous: bool, form: str
) -> None:
    replay = _replay(form)
    engine = VoteEngine(document(FROZEN_ID))

    _evaluate(
        engine,
        replay.url4,
        asynchronous=asynchronous,
        served=replay.served,
        refusal=EngineCapabilityError,
        **replay.options,
    )

    assert engine.log == [*replay.reads, CAPABILITIES]


@_TWINS
@pytest.mark.parametrize("shape", sorted(HELD))
def test_a_held_evaluation_reads_only_its_benchmark_before_the_refusal(
    asynchronous: bool, shape: str
) -> None:
    engine = VoteEngine(document(ROUTER_ID))

    _evaluate(
        engine,
        HELD[shape](),
        asynchronous=asynchronous,
        refusal=ValueError,
        match=SELECT_ALL,
        benchmark="fixture",
    )

    assert engine.log == [BENCHMARK]


@_TWINS
def test_a_held_evaluation_of_explicit_cases_reads_only_its_selection(asynchronous: bool) -> None:
    engine = VoteEngine(document(ROUTER_ID))

    _evaluate(
        engine,
        HELD["quorum-all"](),
        asynchronous=asynchronous,
        refusal=ValueError,
        match=SELECT_ALL,
        benchmark="fixture",
        cases=[1],
    )

    assert engine.log == [SELECTION]


@_TWINS
@_MODES
@pytest.mark.parametrize("shape", ["quorum-all", "numeric-quorum-default", "normalize-none"])
def test_a_held_chat_call_makes_no_request(asynchronous: bool, mode: str, shape: str) -> None:
    engine = VoteEngine(document(ROUTER_ID))

    with pytest.raises(ValueError, match=SELECT_ALL):
        _chat(engine, HELD[shape](), mode, asynchronous=asynchronous)

    assert engine.log == []


def test_a_held_async_endpoint_is_refused_before_a_coroutine_exists() -> None:
    engine = VoteEngine(document(ROUTER_ID))
    client = _async_client(engine)

    with pytest.raises(ValueError, match=SELECT_ALL):
        pending = client.chat.endpoint(HELD["quorum-all"]())
        pending.close()  # unreachable unless the refusal moved into the coroutine

    assert engine.log == []


def test_the_vote_step_is_a_combine_operation_with_no_accounting_row_or_model_entry() -> None:
    compiled = compile_candidate(vote_router(), operators=CATALOG)
    graph = {op.id: op for op in compiled.operations}

    combine = graph["op_synthesis_1"]
    entries = _operation_entries(CaseOperation("op_synthesis_1", None, None), graph, {}, {})

    assert (combine.kind, combine.label) == ("combine", "triage combine")
    assert combine.kind not in _ACCOUNTED_STAGES
    assert entries == []

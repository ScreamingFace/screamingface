"""What one start needs of the Engine, read from its URL4 with no I/O (C12, C15, C18, C19).

FEATURE: Router placement. The two raw entries, `POST /runs` and the root `GET`, refuse a start
whose capability the Engine does not advertise; this reading tells them which one it needs.
INVARIANT: a start with a Router call or a C19 mark is never read as Router-free, and a prompt that
only quotes one never needs a capability.
"""

from __future__ import annotations

import pytest
from router_admission_recipes import by_reference, calling, of_subset
from router_admission_support import (
    BASE,
    BLOCK,
    MARKED_FUSION,
    NEITHER,
    ORDINARY,
    PLACED,
    ROOT,
    UNREADABLE,
    inline,
    rooted,
)
from router_block_support import world
from router_limit_support import LIMITED, names, prepared, start
from router_limit_support import inline as inline_site
from routing_support import Gateway
from test_prepared_root_get_refusals import READABLE

from screamingface_engine.benchmarks.builtins import BUILTIN_BENCHMARKS
from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.definition import Benchmark, link_candidate
from screamingface_engine.benchmarks.picture_admission import node_model_routes
from screamingface_engine.world import gateway_endpoints, router_admission
from screamingface_engine.world.candidate_adapter import install_candidate_invocation
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_admission import (
    ROUTER_START_UNREADABLE,
    RouterUse,
    read_start,
)
from screamingface_engine.world.router_definition_set import RouterLimitError
from screamingface_engine.world.router_prepared_input import QUESTION_BINDING
from screamingface_engine.world.router_spec_ref import selects_one
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE, ROUTER_OPEN_ROUTE
from url4.wire.subrequest import quote_prompt as quote


def _use(url4: str) -> RouterUse:
    return read_start(url4, marked=False, question=True).use


@pytest.mark.parametrize("url4", BASE.values(), ids=BASE.keys())
def test_one_router_at_the_root_of_its_recipe_is_base(url4: str) -> None:
    assert _use(url4) is RouterUse.ROOT


@pytest.mark.parametrize("url4", PLACED.values(), ids=PLACED.keys())
def test_any_other_router_call_or_mark_is_placed(url4: str) -> None:
    assert _use(url4) is RouterUse.PLACED


@pytest.mark.parametrize("url4", NEITHER.values(), ids=NEITHER.keys())
def test_text_that_only_quotes_a_router_holds_none(url4: str) -> None:
    assert _use(url4) is RouterUse.NONE


@pytest.mark.parametrize("url4", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_a_router_start_that_cannot_be_read_whole_is_refused(url4: str) -> None:
    with pytest.raises(RunnerRequestError) as refused:
        _use(url4)

    assert (refused.value.code, refused.value.permanent) == ("invalid_request", True)


@pytest.mark.parametrize("url4", LIMITED.values(), ids=LIMITED.keys())
def test_a_router_limit_keeps_its_own_error(url4: str) -> None:
    with pytest.raises(RouterLimitError):
        _use(url4)


def test_a_root_whose_intent_is_not_its_router_is_placed() -> None:
    assert _use(rooted(BLOCK, "x:0.0:'other'", intent="$x")) is RouterUse.PLACED


def test_the_reading_holds_the_inputs_the_scan_finds() -> None:
    url4 = start([prepared("router_1"), prepared("router_2")])

    reading = read_start(url4, marked=True, question=False)

    assert [source.binding for source in reading.sources or ()] == ["router_1", "router_2"]
    assert reading.use is RouterUse.PLACED


@pytest.mark.parametrize(
    ("body", "use"),
    [(BLOCK, RouterUse.ROOT), (of_subset("router_subset_ga_all"), RouterUse.PLACED)],
    ids=["one candidate", "a subset"],
)
def test_a_prepared_root_is_base_only_when_it_selects_one(body: str, use: RouterUse) -> None:
    # WHY: admission never reads the prepared definition, and its reference tells the two apart.
    assert _use(rooted(by_reference(body))) is use


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"calls":{}}', '{"calls":{"synthesizer":1}}'])
def test_a_spec_that_does_not_state_one_selected_candidate_selects_no_one(text: str) -> None:
    assert not selects_one(text)


@pytest.mark.asyncio
async def test_a_branch_calls_a_model_and_no_other_route_of_the_node() -> None:
    # WHY the node's own list: a route that the Engine adds later must be refused here too.
    async with world(Gateway()) as node:
        install_candidate_invocation(node)
        models, routes = node_model_routes(node), set(node.processor_routes())

    # WHY apart: an ADMIT that no declaration counts is refused, whatever holds it.
    with pytest.raises(RunnerRequestError):
        _use(rooted(calling(ROUTER_ADMIT_ROUTE)))
    uses = {route: _use(rooted(calling(route))) for route in routes - {ROUTER_ADMIT_ROUTE}}
    assert models
    assert {route for route, use in uses.items() if use is RouterUse.ROOT} == models
    assert {use for route, use in uses.items() if route not in models} == {RouterUse.PLACED}


@pytest.mark.parametrize("benchmark", BUILTIN_BENCHMARKS, ids=lambda benchmark: benchmark.id)
@pytest.mark.parametrize(
    ("recipe", "use"), [(ROOT, RouterUse.ROOT), (ORDINARY, RouterUse.NONE)], ids=["root", "model"]
)
def test_every_benchmark_of_the_engine_keeps_the_use_of_its_candidate(
    benchmark: Benchmark, recipe: str, use: RouterUse
) -> None:
    protocol = benchmark.protocol(1)

    assert _use(link_candidate(recipe, protocol)) is use


def test_an_answer_to_a_prepared_question_is_base() -> None:
    reading = read_start(READABLE, marked=True, question=True)

    assert [source.binding for source in reading.sources or ()] == [QUESTION_BINDING]
    assert reading.use is RouterUse.ROOT


def test_a_readable_input_never_hides_a_part_that_cannot_be_read() -> None:
    broken = f"x:0.0:{CANDIDATE_ROUTE}('hi')!{quote(f'({ROUTER_OPEN_ROUTE}')}"

    with pytest.raises(RunnerRequestError, match=ROUTER_START_UNREADABLE):
        read_start(start([prepared("router_1")], broken), marked=True, question=False)


def test_a_marked_start_with_no_input_is_refused() -> None:
    with pytest.raises(RunnerRequestError):
        read_start(ROOT, marked=True, question=False)


def test_a_start_of_many_routers_is_parsed_no_more_often_than_one_of_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY a count and no clock: one parse of the whole start per Router took over a minute of an
    # admission slot at the limit of 256.
    parsed: list[int] = []
    build = vars(router_admission)["build"]

    def counted(expression: str) -> object:
        parsed[-1] += 1
        return build(expression)

    monkeypatch.setitem(vars(router_admission), "build", counted)

    for count in (2, 24):
        parsed.append(0)
        assert _use(start([inline_site(name) for name in names(count)])) is RouterUse.PLACED

    assert parsed[0] == parsed[1]


@pytest.mark.parametrize("url4", [*BASE.values(), *NEITHER.values()], ids=[*BASE, *NEITHER])
def test_every_scan_of_a_start_counts_toward_a_fixed_limit(
    monkeypatch: pytest.MonkeyPatch, url4: str
) -> None:
    # WHY the registry: each scan takes a new one, whatever name the scan is called by.
    taken: list[None] = []
    registry = vars(router_admission)["default_registry"]

    def counted() -> object:
        taken.append(None)
        return registry()

    monkeypatch.setitem(vars(router_admission), "default_registry", counted)

    _use(url4)

    assert 1 <= len(taken) <= 3


@pytest.mark.parametrize("url4", [ROOT, MARKED_FUSION, inline()], ids=["root", "mark", "inline"])
def test_a_start_is_scanned_once(monkeypatch: pytest.MonkeyPatch, url4: str) -> None:
    read: list[str] = []
    inspect = vars(gateway_endpoints)["inspect_execution_carriers"]

    def counted(expression: str, **options: object) -> object:
        read.append(expression)
        return inspect(expression, **options)

    monkeypatch.setitem(vars(gateway_endpoints), "inspect_execution_carriers", counted)

    _use(url4)

    assert read == [url4]

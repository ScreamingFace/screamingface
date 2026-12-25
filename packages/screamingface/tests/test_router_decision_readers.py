"""The readers of a Gate whose decision is a sf.Router, on hand-built values (C15, C18).

FEATURE: Router placement, the stages after a Router. A reader that does not know ``decision``
gives a wrong result without an error, so each one has its own case here. The metadata decoder, the
compiler and the authoring surface still refuse the form; the last test holds that.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, Engine, document, linked
from _router_decision_fixtures import (
    ANSWERED,
    BROKEN_LINKS,
    Placed,
    call,
    checked,
    decoded,
    gate,
    gate_node,
    misplaced_decisions,
    model_node,
    moved_blocks,
    operations,
    pipeline,
    placed,
    plan,
    recipe,
    router_node,
    source,
    text,
    two_routers,
)
from _router_member_fixtures import (
    DEFINITION,
    compiled,
    fusion,
    gate_pipeline,
    llm_router,
    regex_router,
    scoring_router,
    subset_router,
)
from _router_mutations import _named, _top, _with
from test_router_capability_chat import _Engine, _outcomes
from test_router_capability_gate import _missing, _submitted
from url4 import Expression, Iteration

import screamingface as sf
import screamingface._evaluation.capability_requirements as capability
import screamingface._evaluation.url4 as replay
import screamingface.url4 as url4
from screamingface._evaluation import router_decision as readers
from screamingface._evaluation.candidate import (
    _children,
    compile_candidate,
    entry_recipe,
    recipes_need_operators,
)
from screamingface._evaluation.classifier_preflight import recipe_routers, url4_routers
from screamingface._evaluation.router_member_accounting import _owned, candidate_router_plan
from screamingface._evaluation.runner import _operators_sync, _plan_capabilities
from screamingface._evaluation.topology import (
    _encode_topology,
    _RecipeTopology,
    _topology_bindings,
    _topology_from_expression,
)
from screamingface._surface import source_positions
from screamingface.branch import BranchCondition, BranchNode
from screamingface.reducer import MedianNode

PLACEMENT = "router-placement-v1"
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


# --- the value -----------------------------------------------------------------------------------


def test_a_gate_with_a_router_decision_has_no_panel_and_no_decision_reducer() -> None:
    router = llm_router()
    node = recipe(router)

    assert (node.decision, node.panel, node.decision_reducer()) == (router, None, None)
    assert _children(node) == source_positions._children(node) == (router, node.then)


@pytest.mark.parametrize(
    "edit",
    [
        {"decision": sf.Model("acme/one")},
        {"decision": None},
        {"panel": entry_recipe(fusion(["acme/one", "acme/two"]))},
        {"condition": BranchCondition("answered", "eq", 1)},
        {"condition": BranchCondition("answered", "eq", False)},
        {"condition": BranchCondition("answered", "ne", True)},
        {"condition": BranchCondition("agreement", "eq", True)},
        {"condition": BranchCondition("label", "eq", True)},
        {"condition": BranchCondition("answered", "eq", True, sf.RegexClassifier([("a", "a")]))},
        {"then": "abstain"},
        {"then": None},
        {"then": MedianNode()},
        {"otherwise": "fail_closed"},
        {"otherwise": None},
        {"otherwise": sf.Model("acme/other")},
        {"estimates": ({"usd": 1}, None)},
        {"estimates": (None, {"tokens": 1})},
    ],
    ids=str,
)
def test_a_router_decision_takes_one_form_only(edit: dict[str, Any]) -> None:
    form: dict[str, Any] = {
        "condition": ANSWERED,
        "decision": llm_router(),
        "then": sf.Model("acme/after"),
        "otherwise": "abstain",
    }
    BranchNode(**form)

    with pytest.raises(ValueError, match="a gate|a panel condition"):
        BranchNode(**{**form, **edit})


# --- the walk of the url4 ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "candidate",
    [
        lambda: placed(llm_router())[0],
        lambda: two_routers()[0],
        lambda: placed(llm_router(), after="r1:0.0:$router_1")[0],
        lambda: _top(compiled(fusion([llm_router(), gate_pipeline()], quorum=1))),
        lambda: _top(compiled(gate_pipeline())),
        lambda: _top(compiled(subset_router())),
    ],
    ids=["placed", "nested", "broken-link", "member-and-gate", "gate", "subset"],
)
def test_the_scope_walk_yields_every_executable_node_in_the_same_order(
    candidate: Callable[[], Expression],
) -> None:
    value = candidate()
    walked = [node for node, _ in readers.scoped_nodes(value, url4._executable_nodes)]

    assert walked == list(url4._executable_nodes(value))


@pytest.mark.parametrize("change", [{"body": "(("}, {"intent": None}], ids=["body", "intent"])
def test_a_then_body_that_does_not_parse_keeps_the_refusal_of_the_shared_walk(
    change: dict[str, Any],
) -> None:
    candidate, _ = placed(llm_router())
    outer = _named(candidate, "gate_1_block")
    assert isinstance(outer.value, Expression)
    then = _named(outer.value, "gate_1_then")
    assert isinstance(then.value, Iteration)
    block = _with(outer.value, "gate_1_then", replace(then, value=replace(then.value, **change)))
    broken = _with(candidate, "gate_1_block", replace(outer, value=block))

    with pytest.raises(ValueError, match="URL4 Candidate") as shared:
        list(url4._executable_nodes(broken))
    with pytest.raises(ValueError, match="URL4 Candidate") as scoped:
        url4._calls(broken)
    assert str(scoped.value) == str(shared.value)


@pytest.mark.parametrize("value", [lambda: placed(llm_router()), two_routers], ids=["one", "two"])
def test_the_calls_of_a_placed_router_are_exactly_the_calls_the_topology_expects(
    value: Callable[[], Placed],
) -> None:
    candidate, topology = value()
    expected = _topology_bindings(topology)

    assert {name: item.dependencies for name, item in url4._calls(candidate).items()} == {
        name: item.context_dependencies for name, item in expected.items()
    }


_CONTEXT = "context_1:0.0:{input: '$model_7', more: '$router_1_block'}"
_READS: dict[str, tuple[str, tuple[str, ...]]] = {
    "read": (call("model_9"), ("router_1",)),
    "text-order": (
        call("model_9", "{a: '$model_7', b: '$router_1_block', c: '$model_6'}"),
        ("model_7", "router_1", "model_6"),
    ),
    "context": (f"{_CONTEXT}, {call('model_9', '$context_1')}", ("model_7", "router_1")),
    "nested": (f"inner:0.0:({call('model_9')})!'$model_9'", ("router_1",)),
    "inner-gate": (gate(call("model_9"), "model_9", 2), ("router_1",)),
    "join": (call("model_9", "$router_1"), ("router_1",)),
    "escaped": (call("model_9", "$$router_1_block"), ()),
    "longer-name": (call("model_9", "$router_1_blocks"), ()),
    "another-router": (call("model_9", "$router_2_block"), ()),
}


@pytest.mark.parametrize(("body", "edges"), _READS.values(), ids=_READS)
def test_a_call_in_then_reads_the_block_of_its_gates_router_only(
    body: str, edges: tuple[str, ...]
) -> None:
    candidate = text(source(llm_router()), gate(body, "model_9"))

    assert url4._calls(candidate)["model_9"].dependencies == edges


def test_an_inner_then_reads_the_routers_of_both_gates() -> None:
    candidate, _ = two_routers("{a: '$router_2_block', b: '$router_1_block'}")

    assert url4._calls(candidate)["model_9"].dependencies == ("router_2", "router_1")


@pytest.mark.parametrize("place", [0, 2], ids=["before", "after"])
def test_a_call_outside_then_never_reads_the_block(place: int) -> None:
    sources = [source(llm_router()), gate(call("model_9"), "model_9")]
    sources.insert(place, call("model_8"))

    calls = url4._calls(text(*sources))

    assert (calls["model_8"].dependencies, calls["model_9"].dependencies) == ((), ("router_1",))


# --- the link and the scope ----------------------------------------------------------------------


@pytest.mark.parametrize("edit", BROKEN_LINKS.values(), ids=BROKEN_LINKS)
def test_a_broken_link_gives_no_edge_and_no_router(edit: dict[str, str]) -> None:
    broken = placed(llm_router(), **edit)

    assert url4._calls(broken[0])["model_9"].dependencies == ()
    with pytest.raises(ValueError, match=DEFINITION):
        checked(broken)


def test_after_can_read_more_than_the_router() -> None:
    value = placed(llm_router(), after="r1:0.0:$router_1_block, r2:0.0:$keywords_1")

    assert list(checked(value)) == ["router_1_block"]


@pytest.mark.parametrize(
    "router", [llm_router, regex_router, scoring_router, subset_router], ids=lambda x: x.__name__
)
def test_each_router_kind_is_rebuilt_from_its_own_block(router: Callable[[], sf.Router]) -> None:
    assert checked(placed(router())) == {"router_1_block": router()}


def test_the_router_of_an_inner_gate_is_read_in_the_body_that_holds_it() -> None:
    expected = {"router_1_block": llm_router(), "router_2_block": llm_router("second")}

    assert checked(two_routers()) == expected


@pytest.mark.parametrize("value", moved_blocks().values(), ids=moved_blocks())
def test_a_block_in_another_scope_is_not_the_decision_of_a_gate(value: Placed) -> None:
    with pytest.raises(ValueError, match=DEFINITION):
        checked(value)


@pytest.mark.parametrize("name", ["into-then", "out-of-then"])
def test_a_block_in_another_scope_gives_no_edge(name: str) -> None:
    candidate, _ = moved_blocks()[name]

    assert url4._calls(candidate)["model_9"].dependencies == ()


@pytest.mark.parametrize("value", misplaced_decisions().values(), ids=misplaced_decisions())
def test_a_decision_outside_the_path_of_generated_gates_is_refused(value: Placed) -> None:
    with pytest.raises(ValueError, match=DEFINITION):
        checked(value)


# --- the topology readers ------------------------------------------------------------------------


def test_upstream_operations_are_first_on_the_join_of_a_placed_router() -> None:
    bindings = _topology_bindings(two_routers()[1])
    edges = {name: item.operation_dependencies for name, item in bindings.items()}

    assert edges["router_1"] == ("model_8", "selector_1", "model_1", "model_2")
    assert edges["router_2"] == ("router_1", "selector_2", "model_3", "model_4")
    assert (edges["gate_2"], edges["gate_1"]) == (("router_2", "model_9"), ("router_1", "gate_2"))


def test_the_accounting_owner_check_takes_the_upstream_operations_first() -> None:
    _, topology = two_routers()
    decision = topology.stages[1].decision
    assert decision is not None and decision.router is not None
    calls, steps = decision.router, operations(topology)

    owned = _owned("router_1_block", calls, ("model_8",), steps)

    assert owned is not None
    assert {item.id for item in owned} == {
        "op_selector_1",
        "op_model_1",
        "op_model_2",
        "op_router_1",
    }
    for upstream in ((), ("model_9",), ("model_8", "model_8")):
        assert _owned("router_1_block", calls, upstream, steps) is None


def test_each_placed_router_has_its_own_accounting_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    value = two_routers()
    monkeypatch.setattr(url4, "_decode_candidate", lambda text: decoded(value))

    assert len(candidate_router_plan("pipeline", "", operations(value[1])).routers) == 2
    assert candidate_router_plan("pipeline", "", ()).routers == ()


def test_the_calls_of_a_decision_and_of_a_source_in_then_are_gated() -> None:
    query = model_node("model_7", role="query")
    stage = _RecipeTopology(kind="source", name="s", binding="source_1", source="a/b", query=query)
    reads = model_node("model_9", context=(stage,))
    opened = {"model_1", "model_2", "synthesis_1", "model_7", "model_9"}

    for then in (reads, pipeline(stage, model_node("model_9"))):
        value = pipeline(gate_node(router_node(subset_router()), then))
        assert url4._gated_bindings(value) == opened
    # A source that also runs before the Router is called once, outside: its query is not gated.
    shared = pipeline(reads, gate_node(router_node(subset_router()), reads))
    assert url4._gated_bindings(shared) == {"model_1", "model_2", "synthesis_1"}


def test_a_decision_is_a_child_of_its_gate() -> None:
    _, topology = placed(llm_router())
    (stage,) = topology.stages
    decision = stage.decision
    assert decision is not None and decision.router is not None

    assert replay._child_nodes(stage) == (decision, stage.then_branch)
    assert replay._gate_selectors(topology) == {"gate_1": (), "router_1": ()}
    encoded = json.loads(_encode_topology(topology))["recipe"]["stages"][0]
    calls = decision.router.payload()
    node = {"binding": "router_1_block", "calls": calls, "kind": "router", "name": "first"}
    assert encoded["decision"] == node


def test_the_positions_are_the_root_the_direct_members_and_the_decisions() -> None:
    root = router_node(llm_router())
    member = _topology_from_expression(_top(compiled(fusion([llm_router(), "acme/one"]))))
    nested = two_routers()[1]
    plain = _topology_from_expression(_top(compiled(gate_pipeline())))
    values = (root, member, nested, plain)
    found = [[item.binding for item in readers.routers_with_position(value)] for value in values]

    first, later = "router_1_block", "router_2_block"
    assert found == [[first], [first], [first, later], []]
    assert [readers.has_placed_router(value) for value in values] == [False, True, True, False]


# --- readers that fail open ----------------------------------------------------------------------


def test_a_compiled_plan_with_a_placed_router_needs_the_placement_capability() -> None:
    needed = _plan_capabilities((plan(placed(llm_router())),), False, source=False, prepared=False)

    assert needed == {ROUTER_ID, PLACEMENT}


@_TWINS
def test_a_replay_with_a_placed_router_is_refused_before_the_mint(
    monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    value = replay._Replay(plan(placed(llm_router())), (), ())
    monkeypatch.setattr(replay, "_replayed_url4", lambda *args, **options: value)
    engine = Engine(document(ROUTER_ID))
    submission = {"candidates": linked(llm_router())}

    (refused,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert (_missing(refused), engine.log) == ([PLACEMENT], [CAPABILITIES])


def test_chat_text_with_a_placed_router_needs_placement_and_is_below_the_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate, topology = placed(llm_router())
    monkeypatch.setattr(capability, "_topology_from_expression", lambda root: topology)
    value = url4.render(candidate)

    assert capability.chat_capabilities(value) == {ROUTER_ID, PLACEMENT}
    assert capability._router_below_root(value) == "metadata"


def test_the_classifier_preflight_reads_a_placed_router_of_a_url4(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = placed(scoring_router())
    monkeypatch.setattr(url4, "_decode_candidate", lambda text: decoded(value))

    assert url4_routers(plan(value)) == (scoring_router(),)


def test_the_recipe_readers_find_a_placed_router() -> None:
    vote = sf.Router(
        classifier=sf.LLMClassifier("v/selector", labels=["code", "math"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"code": {"model": "v/code"}, "math": {"model": "v/math"}},
        synthesizer=sf.Vote(),
        quorum=1,
    )
    reads: list[bool] = []

    def load(*, fresh: bool = False) -> Any:
        reads.append(fresh)

    assert recipe_routers([recipe(scoring_router())]) == (scoring_router(),)
    assert not recipes_need_operators([recipe(scoring_router())])
    _operators_sync([recipe(vote)], load)
    assert len(reads) == 1


@_TWINS
@pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
def test_chat_refuses_a_recipe_with_a_placed_router(mode: str, asynchronous: bool) -> None:
    engine = _Engine()

    (refused,) = _outcomes(engine, [recipe(llm_router())], mode, asynchronous=asynchronous)

    assert (getattr(refused, "code", refused), engine.log) == ("recipe_not_supported", [])


# --- still closed --------------------------------------------------------------------------------


def test_authoring_the_compiler_and_the_decoder_still_refuse_the_form() -> None:
    candidate, topology = placed(llm_router())
    metadata = f"_sf_recipe:0.0:'{_encode_topology(topology)}'"
    whole = f"{url4.render(candidate).removesuffix(chr(33) + repr('$gate_1_block'))[:-1]}"

    with pytest.raises(TypeError, match="cannot hold a sf.Router"):
        _ = llm_router() >> sf.Model("acme/after")
    with pytest.raises(ValueError, match="a sf.Router decision cannot be compiled"):
        compile_candidate(recipe(llm_router()))
    with pytest.raises(ValueError, match="URL4 Candidate has invalid Gate topology metadata"):
        url4._decode_candidate(f"{whole}, {metadata})!'$gate_1_block'")

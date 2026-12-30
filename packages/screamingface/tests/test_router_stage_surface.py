"""How a chain with a sf.Router before its last stage is written, lowered and refused (C18).

FEATURE: Router placement, the stages after a Router. The lowering puts them in the ``then`` of one
generated Gate whose decision is the Router.
STORY: as a researcher, I write ``router >> model`` and the model reads the Router's answer; a place
a Router cannot take tells me so while I write the recipe.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _prepared_input_fixtures import Inputs, prepare
from _router_decision_fixtures import ANSWERED
from _router_member_fixtures import (
    SIBLING,
    fusion,
    llm_router,
    router_first,
    router_last,
    subset_router,
)
from _router_stage_fixtures import AFTER, VALID, compile_stage, draft_chain, label_gate, named_tail

import screamingface as sf
from screamingface._surface.lowering import lower
from screamingface.branch import BranchNode

UNSUPPORTED = "this placement is not supported in this version"
STAGE = f"Pipeline stage cannot hold a sf.Router: {UNSUPPORTED}"


def _stages(value: object) -> tuple[sf.Recipe, ...]:
    assert isinstance(value, sf.Pipeline)
    return value._stage_values()


def _generated(value: object) -> tuple[object, object]:
    """The decision and the ``then`` of a generated Gate, after its fixed fields are checked."""

    assert isinstance(value, BranchNode)
    assert value.condition == ANSWERED
    assert type(value.condition.value) is bool
    assert (value.panel, value.otherwise, value.name) == (None, "abstain", "gate")
    return value.decision, value.then


# --- the lowering table --------------------------------------------------------------------------


def test_the_stage_after_a_router_is_the_then_of_one_generated_gate() -> None:
    lowered = lower(llm_router() >> sf.Model(AFTER))

    assert (lowered.name, len(_stages(lowered))) == ("gate", 1)
    assert _generated(_stages(lowered)[0]) == (llm_router(), sf.Model(AFTER))


def test_two_stages_after_a_router_are_an_unnamed_pipeline() -> None:
    lowered = lower(draft_chain())

    first, gate = _stages(lowered)
    decision, then = _generated(gate)
    assert (lowered.name, first, decision) == ("a->gate", sf.Model("acme/a"), llm_router())
    assert isinstance(then, sf.Pipeline)
    assert not then._is_named
    assert _stages(then) == (sf.Model("acme/b"), sf.Model("acme/c"))


def test_a_second_router_is_a_pipeline_of_its_own_gate() -> None:
    second = llm_router("second")

    (outer,) = _stages(lower(sf.Pipeline([llm_router(), second, AFTER])))

    decision, then = _generated(outer)
    assert decision == llm_router()
    assert isinstance(then, sf.Pipeline)
    assert not then._is_named
    (inner,) = _stages(then)
    assert _generated(inner) == (second, sf.Model(AFTER))


def test_a_named_pipeline_after_a_router_stays_one_stage() -> None:
    (gate,) = _stages(lower(llm_router() >> named_tail()))

    assert _generated(gate) == (llm_router(), named_tail())


def test_an_authored_name_stays_on_the_chain() -> None:
    lowered = lower(draft_chain("mine"))

    assert isinstance(lowered, sf.Pipeline)
    assert (lowered.name, lowered._is_named) == ("mine", True)


@pytest.mark.parametrize("name", sorted(VALID))
def test_a_second_lowering_returns_the_same_value(name: str) -> None:
    once = lower(VALID[name].build())

    assert lower(once) is once


def test_both_spellings_give_one_chain() -> None:
    after = sf.Model(AFTER)

    assert (llm_router() >> after) == sf.Pipeline([llm_router(), AFTER])
    assert sf.Model("acme/a") >> (llm_router() >> after) == sf.Pipeline(
        ["acme/a", llm_router(), AFTER]
    )
    assert compile_stage(llm_router() >> after) == compile_stage(sf.Pipeline([llm_router(), AFTER]))


def test_a_chain_without_a_router_is_not_folded() -> None:
    chain = sf.Model("acme/a") >> label_gate() >> sf.Model(AFTER)

    assert _stages(lower(chain))[0] == sf.Model("acme/a")
    assert len(_stages(lower(chain))) == 3


def test_a_block_after_a_router_can_still_be_open() -> None:
    opened = llm_router() >> sf.Fanout([SIBLING, "acme/other"])
    assert isinstance(opened, sf.Pipeline)

    closed = opened >> sf.Synthesize("acme/writer")

    assert opened._open
    assert compile_stage(closed).models[-3:] == (SIBLING, "acme/other", "acme/writer")
    with pytest.raises(ValueError, match="the chain ends inside a sf.Fanout block"):
        compile_stage(opened)


def test_the_generated_gate_shows_its_decision() -> None:
    (gate,) = _stages(lower(llm_router() >> sf.Model(AFTER)))

    text = repr(gate)

    assert "decision=" in text
    assert "first/code" in text


def test_the_chain_shows_what_the_user_wrote() -> None:
    chain = llm_router() >> sf.Model(AFTER)
    assert isinstance(chain, sf.Pipeline)

    assert repr(chain) == f"Pipeline([{llm_router()!r}, Model({AFTER!r})])"
    # The card names the Router as any nested recipe, and shows no generated Gate.
    card = chain._repr_html_()
    assert "nested router" in card
    assert "gate" not in card.partition("</style>")[2]


# --- refused positions ---------------------------------------------------------------------------


def _prepared() -> sf.Router:
    router = llm_router()
    return router.with_prepared_definition(
        prepare(Inputs(), "sync", "prepare_router_definition", router)
    )


# A Router that ends the chain is accepted.
LAST: dict[str, Callable[[], object]] = {
    "last-stage": lambda: sf.Model("acme/a") >> llm_router(),
    "last-of-two-routers": lambda: llm_router() >> llm_router("second"),
    "alone": lambda: sf.Pipeline([llm_router()]),
    "last-of-a-named-chain": lambda: sf.Pipeline([llm_router(), llm_router("second")], name="x"),
}


@pytest.mark.parametrize("name", sorted(LAST))
def test_a_router_that_ends_a_chain_is_accepted_when_it_is_written(name: str) -> None:
    chain = LAST[name]()

    assert isinstance(chain, sf.Pipeline)
    assert isinstance(chain._stage_values()[-1], sf.Router)


STAGES: dict[str, Callable[[], object]] = {
    "optional-chain": lambda: sf.Pipeline([llm_router(), AFTER], optional=True),
    "prepared": lambda: _prepared() >> sf.Model(AFTER),
    "prepared-later": lambda: sf.Pipeline([llm_router(), _prepared(), AFTER]),
    "in-a-named-stage": lambda: (
        sf.Pipeline([llm_router(), AFTER], name="x") >> sf.Model("acme/last")
    ),
    "in-a-named-last-stage": lambda: (
        sf.Model("acme/a") >> sf.Pipeline([llm_router(), AFTER], name="x")
    ),
    "member-block-then-stage": lambda: router_first() >> sf.Model(AFTER),
    "stage-then-member-block": lambda: sf.Model("acme/a") >> router_last(),
    "router-then-member-block": lambda: llm_router("other") >> router_first(),
    "router-then-open-member-block": lambda: llm_router("x") >> sf.Fanout([llm_router(), SIBLING]),
}


@pytest.mark.parametrize("name", sorted(STAGES))
def test_a_chain_position_that_takes_no_router_is_refused_when_it_is_written(name: str) -> None:
    with pytest.raises(TypeError) as caught:
        STAGES[name]()

    assert str(caught.value) == STAGE


def test_a_nested_chain_with_a_router_is_no_fanout_member() -> None:
    chain = llm_router() >> sf.Model(AFTER)

    with pytest.raises(TypeError, match=f"cannot hold a sf.Router: {UNSUPPORTED}$"):
        sf.Fanout([chain, SIBLING])


def test_a_generated_gate_is_a_stage_only() -> None:
    (gate,) = _stages(lower(llm_router() >> sf.Model(AFTER)))

    with pytest.raises(TypeError, match=f"cannot hold a sf.Router: {UNSUPPORTED}$"):
        sf.Fanout([gate, SIBLING])


@pytest.mark.parametrize(
    "build",
    [
        lambda chain: sf.Gate(
            when=sf.label(sf.RegexClassifier([("x", "x")])) == "x", then=chain, otherwise=SIBLING
        ),
        lambda chain: sf.Cascade(chain, sf.escalate_if(sf.unanswered()), sf.Model(SIBLING)),
        lambda chain: sf.Fanout([SIBLING, "acme/b"]) >> sf.Synthesize(chain),
    ],
    ids=["gate-branch", "cascade-tier", "writer"],
)
def test_the_other_positions_refuse_a_chain_with_a_router(
    build: Callable[[sf.Recipe], object],
) -> None:
    chain = llm_router() >> sf.Model(AFTER)
    assert isinstance(chain, sf.Pipeline)

    with pytest.raises(TypeError) as caught:
        build(chain)

    assert str(caught.value).endswith(f" cannot hold a sf.Router: {UNSUPPORTED}")


def test_the_member_rows_keep_their_messages() -> None:
    with pytest.raises(ValueError, match="in this version a sf.Router member selects one"):
        sf.Fanout([subset_router(), SIBLING])
    assert compile_stage(fusion([llm_router(), SIBLING]))


def test_a_corrective_loop_after_a_router_keeps_its_stage_message() -> None:
    loop = sf.CorrectiveLoop(["acme/one", "acme/two"], judge="acme/judge")

    with pytest.raises(TypeError) as caught:
        _ = llm_router() >> sf.Model("acme/m") >> loop

    expected = "Pipeline stage must be a model route, a sf.Model or a sf.Pipeline"
    assert str(caught.value) == expected

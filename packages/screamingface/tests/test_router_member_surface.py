"""Where a sf.Router can be written (C18): the root, or a direct member of the root sf.Fusion.

FEATURE: Router placement, the direct root Fusion member.
STORY: as a researcher, I put a Router beside other members of one Fusion that a model closes; any
other place refuses it while I write the Recipe, with the position to fix.
INVARIANT: every refusal is raised when the Recipe is written, before a compile or a request.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _prepared_input_fixtures import Inputs, prepare
from _router_member_fixtures import (
    ORDERS,
    SIBLING,
    WRITER,
    fusion,
    llm_router,
    regex_router,
    router_first,
    subset_router,
)

import screamingface as sf
from screamingface._surface.gate import Condition

_RULE = "this placement is not supported in this version"


def _refused(build: Callable[[], object], error: type[Exception], message: str) -> None:
    with pytest.raises(error) as caught:
        build()
    assert type(caught.value) is error
    assert str(caught.value) == message


def _prepared() -> sf.Router:
    router = llm_router()
    ref = prepare(Inputs(), "sync", "prepare_router_definition", router)
    assert isinstance(ref, sf.PreparedRouterDefinition), ref
    return router.with_prepared_definition(ref)


def _condition() -> Condition:
    return sf.label(sf.LLMClassifier("g/s", labels=["code", "math"])) == "code"


# --- the supported form --------------------------------------------------------------------------


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_a_router_member_of_one_closed_fusion_is_accepted(order: str) -> None:
    recipe = ORDERS[order]()

    assert isinstance(recipe, sf.Pipeline)
    assert repr(recipe)
    assert recipe._repr_html_()


def test_the_fusion_shortcut_builds_the_same_recipe() -> None:
    assert sf.Fusion([llm_router(), SIBLING], synthesizer=WRITER) == router_first()


def test_an_unnamed_pipeline_of_the_one_block_is_the_same_recipe() -> None:
    assert sf.Pipeline([router_first()]) == router_first()


def test_an_open_block_with_a_router_member_can_be_closed_later() -> None:
    chain = sf.Pipeline([sf.Fanout([llm_router(), SIBLING])])

    assert chain >> sf.Synthesize(WRITER) == router_first()


# --- the position row ----------------------------------------------------------------------------

_HOLDERS: dict[str, Callable[[], sf.Recipe]] = {"router": llm_router, "fusion": router_first}
_POSITIONS: dict[str, Callable[[sf.Recipe], object]] = {
    "Pipeline stage": lambda value: sf.Pipeline(["a/b", value]),
    "sf.Synthesize model": sf.Synthesize,
    "CorrectiveLoop member": lambda value: sf.CorrectiveLoop([value, "a/b"], judge="a/j"),
    "CorrectiveLoop judge": lambda value: sf.CorrectiveLoop(["a/b", "a/c"], judge=value),
    "SelfCorrective model": sf.SelfCorrective,
    "sf.Gate then=": lambda value: sf.Gate(when=_condition(), then=value, otherwise="a/b"),
    "sf.Gate otherwise=": lambda value: sf.Gate(when=_condition(), then="a/b", otherwise=value),
    "sf.Cascade tier": lambda value: sf.Cascade(value, sf.escalate_if(sf.unanswered()), "a/b"),
}


# The positions below that take a Router itself, with what each one builds: the last stage of a
# Pipeline, the writer of a block, the two branches of a Gate and a tier of a Cascade.
_TAKES_A_ROUTER: dict[str, type[object]] = {
    "Pipeline stage": sf.Pipeline,
    "sf.Synthesize model": sf.Synthesize,
    "sf.Cascade tier": sf.Pipeline,
    "sf.Gate then=": sf.Gate,
    "sf.Gate otherwise=": sf.Gate,
}


@pytest.mark.parametrize("position", sorted(_TAKES_A_ROUTER))
def test_a_last_stage_a_writer_a_gate_branch_and_a_cascade_tier_take_a_router(
    position: str,
) -> None:
    assert isinstance(_POSITIONS[position](_HOLDERS["router"]()), _TAKES_A_ROUTER[position])


@pytest.mark.parametrize("holder", sorted(_HOLDERS))
def test_a_budget_takes_a_router_and_a_recipe_that_holds_one(holder: str) -> None:
    assert isinstance(sf.WithBudget(_HOLDERS[holder](), max_tokens=10), sf.WithBudget)


@pytest.mark.parametrize(
    ("position", "holder"),
    [
        (position, holder)
        for position in sorted(_POSITIONS)
        for holder in sorted(_HOLDERS)
        if holder != "router" or position not in _TAKES_A_ROUTER
    ],
)
def test_every_other_position_refuses_a_router_and_a_recipe_that_holds_one(
    position: str, holder: str
) -> None:
    # WHY one text: an unnamed chain in a Pipeline is flattened, so it meets the chain row instead.
    value = _HOLDERS[holder]()

    _refused(
        lambda: _POSITIONS[position](value),
        TypeError,
        f"{position} cannot hold a sf.Router: {_RULE}",
    )


def test_a_member_that_holds_a_router_is_refused_but_a_router_is_not() -> None:
    _refused(
        lambda: sf.Fanout([SIBLING, router_first()]),
        TypeError,
        f"sf.Fanout member cannot hold a sf.Router: {_RULE}",
    )
    assert sf.Fanout([SIBLING, llm_router()])


def test_the_last_cascade_tier_takes_a_router_but_no_recipe_that_holds_one() -> None:
    tier = sf.Fanout(["a/b", "a/c", "a/d"]) >> sf.Vote()
    line = sf.escalate_if(sf.agreement() < 0.5)

    assert isinstance(sf.Cascade(tier, line, llm_router()), sf.Pipeline)
    _refused(
        lambda: sf.Cascade(tier, line, router_first()),
        TypeError,
        f"sf.Cascade tier cannot hold a sf.Router: {_RULE}",
    )


# --- the member rows -----------------------------------------------------------------------------


def _skip_gate() -> sf.Gate:
    return sf.Gate(when=_condition(), then="a/b")


_MEMBERS: dict[str, tuple[Callable[[], list[str | sf.Recipe]], str]] = {
    "prepared": (
        lambda: [SIBLING, _prepared()],
        "sf.Fanout member 2 cannot be a sf.Router with a prepared definition: in this version a "
        "prepared sf.Router runs only at the root",
    ),
    "select-all": (
        lambda: [SIBLING, subset_router()],
        'sf.Fanout member 2 cannot be a sf.Router with select="all": in this version a sf.Router '
        "member selects one candidate",
    ),
    "source": (
        lambda: [llm_router(), SIBLING, sf.DataSource("syfthub/a/b", query="q")],
        "sf.Fanout member 3 cannot hold a sf.DataSource or a sf.Model with context=: in this "
        "version a sf.Fanout with a sf.Router member reads no source",
    ),
    "context": (
        lambda: [
            sf.Model("a/b", context=[sf.DataSource("syfthub/a/b", query="q")]),
            llm_router(),
        ],
        "sf.Fanout member 1 cannot hold a sf.DataSource or a sf.Model with context=: in this "
        "version a sf.Fanout with a sf.Router member reads no source",
    ),
    "skip-gate": (
        lambda: [llm_router(), _skip_gate()],
        "sf.Fanout member 2 cannot be a skip-Gate member beside a sf.Router member: in this "
        "version a sf.Fanout with a sf.Router member has no skip member",
    ),
}


@pytest.mark.parametrize("row", sorted(_MEMBERS))
def test_a_fanout_refuses_what_its_router_member_cannot_run_beside(row: str) -> None:
    members, message = _MEMBERS[row]
    values = members()

    _refused(lambda: sf.Fanout(values), ValueError, message)


def test_the_member_rows_apply_in_table_order() -> None:
    # The skip Gate is first in the list, the select="all" row first in the table.
    values = [_skip_gate(), subset_router()]

    with pytest.raises(ValueError, match=r'^sf\.Fanout member 2 cannot be .* select="all"'):
        sf.Fanout(values)


def test_an_existing_member_refusal_comes_first() -> None:
    choice = _condition()
    values = [subset_router(), sf.Gate(when=choice, then="a/b", otherwise="a/c")]

    with pytest.raises(ValueError, match="a sf.Fanout member may be a sf.Gate only without"):
        sf.Fanout(values)


# --- the block row -------------------------------------------------------------------------------


def _judged(fanout: sf.Fanout) -> object:
    return fanout >> sf.Judge("a/j", rubric="score") >> sf.ArgMax(sf.signal("score:judge"))


_CLOSERS: dict[str, tuple[Callable[[sf.Fanout], object], str]] = {
    "vote": (lambda fanout: fanout >> sf.Vote(), "Vote"),
    "judge": (_judged, "Judge"),
    "narrow": (lambda fanout: fanout >> sf.Concat() >> sf.Synthesize(WRITER), "Concat"),
    "gate": (
        lambda fanout: fanout >> sf.Gate(when=sf.agreement() >= 0.5, then=sf.Vote()),
        "Gate",
    ),
}


@pytest.mark.parametrize("closer", sorted(_CLOSERS))
def test_only_a_writer_closes_a_block_with_a_router_member(closer: str) -> None:
    build, step = _CLOSERS[closer]
    fanout = sf.Fanout([SIBLING, regex_router(), llm_router("second")])

    _refused(
        lambda: build(fanout),
        ValueError,
        f"a sf.Fanout block with a sf.Router member (member 2) is closed only by sf.Synthesize, "
        f"not sf.{step}: in this version only sf.Synthesize reads a sf.Router member",
    )


# --- the chain row -------------------------------------------------------------------------------


def _open() -> sf.Fanout:
    return sf.Fanout([llm_router(), SIBLING])


_CHAINS: dict[str, Callable[[], object]] = {
    "stage-before": lambda: sf.Model("a/b") >> _open(),
    "stage-after": lambda: router_first() >> sf.Model("a/b"),
    "second-block": lambda: router_first() >> sf.Fanout(["a/b"]),
    "second-block-holds-it": lambda: fusion(["a/b"]) >> _open(),
    "named": lambda: sf.Pipeline([router_first()], name="group"),
    "optional": lambda: sf.Fusion([llm_router()], synthesizer=WRITER, optional=True),
}


@pytest.mark.parametrize("chain", sorted(_CHAINS))
def test_a_chain_holds_a_router_only_in_its_one_unnamed_block(chain: str) -> None:
    _refused(_CHAINS[chain], TypeError, f"Pipeline stage cannot hold a sf.Router: {_RULE}")


# --- the controls --------------------------------------------------------------------------------


def test_the_same_places_still_take_a_recipe_with_no_router() -> None:
    plain = fusion([SIBLING, "a/b"])

    assert sf.Pipeline(["a/b", plain], name="group")
    assert sf.Fanout([plain, SIBLING]) >> sf.Vote()
    assert sf.Synthesize(plain)
    assert sf.Gate(when=_condition(), then=plain, otherwise="a/b")
    assert sf.WithBudget(plain, max_tokens=10)

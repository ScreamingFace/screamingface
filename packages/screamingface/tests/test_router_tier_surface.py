"""How a sf.Router is written as a tier of a sf.Cascade, and what still refuses it (C18).

FEATURE: Router placement, the Cascade tier.
STORY: as a researcher, I try my Router first and call the expensive model only on the Cases it
gives no answer to; a tier that cannot hold a Router tells me so while I write the recipe.
INVARIANT: the optional mark belongs to the slot the Cascade builds, never to the sf.Router, and an
author's own block with a Router member is still closed by sf.Synthesize alone.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _prepared_input_fixtures import Inputs, prepare
from _router_branch_fixtures import input_gate
from _router_last_fixtures import draft_then
from _router_member_fixtures import llm_router, regex_router, router_first, subset_router
from _router_stage_fixtures import AFTER, vote_router
from _router_tier_fixtures import LAST, LINE, LOW, OTHER, SECOND, VALID, panel_tier

import screamingface as sf
from screamingface._surface.cascade import EscalateIf
from screamingface._surface.lowering import lower
from screamingface.blocks import ReduceNode
from screamingface.branch import BranchCondition, BranchNode
from screamingface.fusion import FusionNode
from screamingface.reducer import VoteNode

UNSUPPORTED = "cannot hold a sf.Router: this placement is not supported in this version"
SHAPE = (
    "a cascade tier before a sf.escalate_if line must end in a reducer step such as "
    "sf.Vote(): write sf.Fanout([m], signals=...) >> sf.Vote()"
)
CLOSED = (
    "a sf.Fanout block with a sf.Router member (member 1) is closed only by sf.Synthesize, not "
    "sf.{step}: in this version only sf.Synthesize reads a sf.Router member"
)
PREPARED = (
    "sf.Fanout member 1 cannot be a sf.Router with a prepared definition: in this version a "
    "prepared sf.Router runs only at the root"
)
SUBSET = (
    'sf.Fanout member 1 cannot be a sf.Router with select="all": in this version a sf.Router '
    "member selects one candidate"
)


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


def _gate(recipe: object) -> BranchNode:
    assert isinstance(recipe, BranchNode)
    return recipe


def _tier(router: sf.Router) -> FusionNode:
    return FusionNode([router], synthesizer=VoteNode(), quorum=0)


# --- accepted and lowered ------------------------------------------------------------------------


@pytest.mark.parametrize("build", [llm_router, regex_router], ids=["llm", "regex"])
def test_a_router_before_an_unanswered_line_is_the_one_member_of_its_tier(
    build: Callable[[], sf.Router],
) -> None:
    gate = _gate(lower(sf.Cascade(build(), LINE, OTHER)))

    assert gate.condition == BranchCondition("answered", "eq", True)
    assert gate.panel is not None
    assert gate.panel == _tier(build())
    assert gate.then is gate.panel.synthesizer
    assert gate.otherwise == sf.Model(OTHER)


def test_the_router_of_a_tier_is_the_one_the_author_wrote() -> None:
    router = llm_router()

    gate = _gate(lower(sf.Cascade(router, LINE, OTHER)))

    assert gate.panel is not None
    assert gate.panel.members[0] is router
    assert router.optional is False


@pytest.mark.parametrize("build", [llm_router, subset_router, vote_router])
def test_a_router_after_the_last_line_is_the_whole_otherwise(
    build: Callable[[], sf.Router],
) -> None:
    second = _gate(lower(sf.Cascade(OTHER, LINE, build())))
    third = _gate(lower(sf.Cascade(OTHER, LINE, SECOND, LINE, build())))

    assert second.otherwise == build()
    assert _gate(third.otherwise).otherwise == build()


def test_each_later_tier_is_the_otherwise_of_the_gate_before_it() -> None:
    first = _gate(lower(VALID["two-tiers"].build()))
    second = _gate(first.otherwise)

    assert first.panel == _tier(llm_router())
    assert second.panel == _tier(llm_router("second"))
    assert second.otherwise == sf.Model(OTHER)


@pytest.mark.parametrize("name", sorted(VALID))
def test_a_cascade_with_a_router_can_be_shown_and_lowered_again(name: str) -> None:
    recipe = VALID[name].build()
    once = lower(recipe)

    assert isinstance(recipe, sf.Pipeline)
    assert repr(recipe)
    assert recipe._repr_html_()
    assert lower(once) is once
    assert VALID[name].build() == recipe


def test_a_model_tier_keeps_its_gate_form() -> None:
    fanout = sf.Fanout([sf.Model(OTHER, optional=True)], quorum=0)
    gate = sf.Gate(when=sf.answered(), then=sf.Vote(), otherwise=SECOND)

    assert sf.Cascade(OTHER, LINE, SECOND) == fanout >> gate
    assert repr(sf.Cascade(OTHER, LINE, SECOND)) == repr(fanout >> gate)


# --- a line that is not sf.unanswered() ----------------------------------------------------------


_LINES: dict[str, EscalateIf] = {
    "agreement": LOW,
    "chosen": sf.escalate_if(sf.signal("lp").chosen() < 0.7),
    "mean": sf.escalate_if(sf.signal("lp").mean() < 0.7),
}


@pytest.mark.parametrize("line", sorted(_LINES))
@pytest.mark.parametrize("build", [llm_router, subset_router, _prepared])
def test_a_router_takes_no_line_that_reads_a_number(
    build: Callable[[], sf.Router], line: str
) -> None:
    value, reads = build(), _LINES[line]

    _refused(lambda: sf.Cascade(value, reads, OTHER), TypeError, SHAPE)
    _refused(lambda: sf.Cascade(OTHER, LINE, value, reads, SECOND), TypeError, SHAPE)


# --- a tier that only holds a Router -------------------------------------------------------------


HOLDERS: dict[str, Callable[[], sf.Recipe]] = {
    "chain-that-starts-with-it": lambda: llm_router() >> sf.Model(AFTER),
    "chain-that-ends-in-it": lambda: draft_then(llm_router()),
    "chain-of-one": lambda: sf.Pipeline([llm_router()]),
    "fusion": router_first,
    "gate": lambda: input_gate(llm_router()),
    "cascade": lambda: sf.Cascade(llm_router(), LINE, OTHER),
    "cascade-last": lambda: sf.Cascade(OTHER, LINE, llm_router()),
}
PLACES: dict[str, Callable[[sf.Recipe], object]] = {
    "first": lambda value: sf.Cascade(value, LINE, OTHER),
    "first-on-a-number": lambda value: sf.Cascade(value, LOW, OTHER),
    "middle": lambda value: sf.Cascade(OTHER, LINE, value, LINE, SECOND),
    "last": lambda value: sf.Cascade(OTHER, LINE, value),
    "third": lambda value: sf.Cascade(OTHER, LINE, SECOND, LINE, value),
}


@pytest.mark.parametrize("place", sorted(PLACES))
@pytest.mark.parametrize("holder", sorted(HOLDERS))
def test_a_recipe_that_holds_a_router_is_no_tier(holder: str, place: str) -> None:
    value = HOLDERS[holder]()

    _refused(lambda: PLACES[place](value), TypeError, f"sf.Cascade tier {UNSUPPORTED}")


# --- a prepared Router and a subset Router -------------------------------------------------------


@pytest.mark.parametrize("place", ["first", "middle"])
@pytest.mark.parametrize(
    ("build", "message"), [(_prepared, PREPARED), (subset_router, SUBSET)], ids=["prepared", "all"]
)
def test_a_tier_before_a_line_keeps_the_member_messages(
    build: Callable[[], sf.Router], message: str, place: str
) -> None:
    value = build()

    _refused(lambda: PLACES[place](value), ValueError, message)


@pytest.mark.parametrize("outcome", [sf.abstain(), sf.fail()], ids=["abstain", "fail"])
@pytest.mark.parametrize(
    ("build", "message"), [(_prepared, PREPARED), (subset_router, SUBSET)], ids=["prepared", "all"]
)
def test_a_tier_before_a_line_and_an_outcome_keeps_the_member_messages(
    build: Callable[[], sf.Router], message: str, outcome: Any
) -> None:
    value = build()

    _refused(lambda: sf.Cascade(value, LINE, outcome), ValueError, message)


@pytest.mark.parametrize("place", ["last", "third"])
def test_a_prepared_router_is_no_last_tier(place: str) -> None:
    value = _prepared()

    _refused(lambda: PLACES[place](value), TypeError, f"sf.Cascade tier {UNSUPPORTED}")


def test_a_source_in_another_tier_is_refused_first() -> None:
    source = sf.Model("a/b", context=[sf.DataSource("syfthub/a/b", query="q")])
    value = _prepared()

    with pytest.raises(ValueError, match=r"^sf\.Cascade tier 1 "):
        sf.Cascade(source, LINE, value)


# --- an author's own block and Gate --------------------------------------------------------------


AUTHORED: dict[str, tuple[Callable[[], object], str]] = {
    "vote": (lambda: sf.Fanout([llm_router()]) >> sf.Vote(), "Vote"),
    "vote-quorum-0": (lambda: sf.Fanout([llm_router()], quorum=0) >> sf.Vote(), "Vote"),
    "median": (lambda: sf.Fanout([llm_router()], quorum=0) >> sf.Median(), "Median"),
    "gate": (
        lambda: (
            sf.Fanout([llm_router()], quorum=0)
            >> sf.Gate(when=sf.answered(), then=sf.Vote(), otherwise=OTHER)
        ),
        "Gate",
    ),
    "gate-abstain": (
        lambda: sf.Fanout([llm_router()], quorum=0) >> sf.Gate(when=sf.answered(), then=sf.Vote()),
        "Gate",
    ),
    "tier": (lambda: sf.Cascade(sf.Fanout([llm_router()]) >> sf.Vote(), LINE, OTHER), "Vote"),
}


@pytest.mark.parametrize("name", sorted(AUTHORED))
def test_an_authored_block_with_a_router_is_still_closed_by_a_writer(name: str) -> None:
    build, step = AUTHORED[name]

    _refused(build, ValueError, CLOSED.format(step=step))


def _line_of(*parts: Any) -> Any:
    """The Gate that a sf.Cascade made of its first line, as its ``steps`` give it."""

    recipe = sf.Cascade(*parts)
    assert isinstance(recipe, sf.Pipeline)
    return recipe.steps[-1]


_ONE = sf.Fanout([llm_router()], quorum=0)
_YES = sf.Filter(where=sf.matches("yes"))
REUSED: dict[str, tuple[Callable[[], object], str]] = {
    "a-second-member": (
        lambda: sf.Fanout([llm_router(), SECOND], quorum=0) >> _line_of(OTHER, LINE, SECOND),
        "Gate",
    ),
    "quorum-all": (lambda: sf.Fanout([llm_router()]) >> _line_of(OTHER, LINE, SECOND), "Gate"),
    "another-line": (lambda: _ONE >> _line_of(panel_tier(), LOW, SECOND), "Gate"),
    "another-step": (
        lambda: _ONE >> _line_of(sf.Fanout([OTHER]) >> sf.Median(), LINE, SECOND),
        "Gate",
    ),
    "a-step-between": (lambda: _ONE >> _YES >> _line_of(OTHER, LINE, SECOND), "Filter"),
}


@pytest.mark.parametrize("name", sorted(REUSED))
def test_the_gate_of_a_cascade_line_closes_no_other_block_with_a_router(name: str) -> None:
    build, step = REUSED[name]

    _refused(build, ValueError, CLOSED.format(step=step))


def test_only_a_block_with_one_router_is_a_router_tier() -> None:
    from screamingface._surface.router_positions import is_router_tier

    model = FusionNode([sf.Model(OTHER)], synthesizer=VoteNode(), quorum=0)

    assert is_router_tier(_tier(llm_router()))
    assert not is_router_tier(model)


@pytest.mark.parametrize("name", ["first", "last", "two-tiers"])
@pytest.mark.parametrize("side", ["then", "otherwise"])
def test_an_authored_gate_takes_no_cascade_with_a_router(side: str, name: str) -> None:
    value = VALID[name].build()
    panel = sf.Fanout(["a/b", "a/c"])

    def build() -> object:
        if side == "then":
            return input_gate(value)
        return panel >> sf.Gate(when=sf.answered(), then=sf.Vote(), otherwise=value)

    _refused(build, TypeError, f"sf.Gate {side}= {UNSUPPORTED}")


# --- a place that takes no Cascade with a Router -------------------------------------------------


ELSEWHERE: dict[str, tuple[Callable[[sf.Recipe], object], str]] = {
    "stage-after": (lambda value: sf.Model("a/b") >> value, "Pipeline stage"),
    "stage-before": (lambda value: value >> sf.Model("a/b"), "Pipeline stage"),
    "named-chain": (lambda value: sf.Pipeline([value], name="mine"), "Pipeline stage"),
    "optional-chain": (lambda value: sf.Pipeline([value], optional=True), "Pipeline stage"),
    "member": (lambda value: sf.Fanout([value, OTHER]), "sf.Fanout member"),
    "writer": (
        lambda value: sf.Fanout(["a/b", "a/c"]) >> sf.Synthesize(value),
        "sf.Synthesize model",
    ),
    "budget": (lambda value: sf.WithBudget(value, max_tokens=10), "sf.WithBudget recipe"),
    "loop-member": (
        lambda value: sf.CorrectiveLoop([value, "a/b"], judge="a/j"),
        "CorrectiveLoop member",
    ),
    "self-corrective": (sf.SelfCorrective, "SelfCorrective model"),
}


@pytest.mark.parametrize("name", ["first", "last"])
@pytest.mark.parametrize("place", sorted(ELSEWHERE))
def test_a_cascade_with_a_router_is_the_whole_recipe(place: str, name: str) -> None:
    build, position = ELSEWHERE[place]
    value = VALID[name].build()

    _refused(lambda: build(value), TypeError, f"{position} {UNSUPPORTED}")


def test_an_open_cascade_with_no_router_keeps_its_places() -> None:
    plain = sf.Cascade(OTHER, LINE, SECOND)

    assert sf.Model("a/a") >> plain
    assert sf.Cascade(OTHER, LINE, plain)
    assert sf.Cascade(panel_tier(), LOW, SECOND)
    assert input_gate(plain)


# --- the internal node ---------------------------------------------------------------------------


def _node(**changes: Any) -> BranchNode:
    panel = _tier(llm_router())
    fields: dict[str, Any] = {
        "condition": BranchCondition("answered", "eq", True),
        "then": panel.synthesizer,
        "otherwise": sf.Model(OTHER),
        "panel": panel,
    }
    return BranchNode(**(fields | changes))


def _panel(router: sf.Router, **changes: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {"synthesizer": VoteNode(), "quorum": 0}
    panel = FusionNode([router], **(fields | changes))
    return {"panel": panel, "then": panel.synthesizer}


_MIXED = FusionNode([llm_router(), sf.Model(OTHER)], synthesizer=VoteNode(), quorum=0)
_SECOND = FusionNode([sf.Model(OTHER), llm_router()], synthesizer=VoteNode(), quorum=0)
NODES: dict[str, Callable[[], dict[str, Any]]] = {
    "agreement": lambda: {"condition": BranchCondition("agreement", ">=", 0.5)},
    "unanswered": lambda: {"condition": BranchCondition("answered", "eq", False)},
    "one-for-true": lambda: {"condition": BranchCondition("answered", "eq", 1)},
    "recipe-then": lambda: {"then": sf.Model(SECOND)},
    "word-then": lambda: {"then": "abstain"},
    "step-otherwise": lambda: {"otherwise": VoteNode()},
    "skip-otherwise": lambda: {"otherwise": None},
    "estimate": lambda: {"estimates": ({"usd": 1.0}, None)},
    "quorum-all": lambda: _panel(llm_router(), quorum="all"),
    "quorum-1": lambda: _panel(llm_router(), quorum=1),
    "named": lambda: _panel(llm_router(), name="tier"),
    "optional": lambda: _panel(llm_router(), optional=True),
    "median": lambda: _panel(
        llm_router(), synthesizer=ReduceNode("median", extract=sf.Extract("last_number"))
    ),
    "last-number": lambda: _panel(llm_router(), synthesizer=VoteNode(extract="last_number")),
    "weights": lambda: _panel(llm_router(), synthesizer=VoteNode(weights=[1.0])),
    "a-second-member": lambda: {"panel": _MIXED, "then": _MIXED.synthesizer},
    "a-router-second": lambda: {"panel": _SECOND, "then": _SECOND.synthesizer},
}


@pytest.mark.parametrize("name", sorted(NODES))
def test_the_gate_node_over_a_router_has_the_form_a_cascade_makes(name: str) -> None:
    changes = NODES[name]()
    assert _node()

    with pytest.raises(ValueError, match="a gate over a sf.Router tier"):
        _node(**changes)


@pytest.mark.parametrize("name", sorted(LAST))
def test_a_router_after_the_last_line_adds_no_member(name: str) -> None:
    gate: object = lower(LAST[name].build())
    while isinstance(gate, BranchNode):
        assert gate.panel is not None
        assert not any(isinstance(member, sf.Router) for member in gate.panel.members)
        gate = gate.otherwise

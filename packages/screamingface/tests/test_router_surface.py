"""The authored Router values: sf.ScoringClassifier, sf.RoutingPolicy and sf.Router (C1).

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, C1 and C16). Construction makes no I/O,
copies and freezes its inputs, and checks each argument in signature order, then the cross-field
rules. An unnamed Router is named ``router`` (N1). ``select="all"`` compiles with a Model
synthesizer and optional default; with a Vote synthesizer it is authored but not compiled.
STORY: as a benchmark author, I get a clear TypeError or ValueError naming the argument I got
wrong, before anything runs.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _router_mutations import envelope, node

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate


def _scoring(**fields: Any) -> Any:
    return sf.ScoringClassifier("standin/laya", **fields)


def _two(**extra: Any) -> dict[str, dict[str, Any]]:
    return {"general": {"model": "provider/general", **extra}, "code": {"model": "provider/code"}}


def _router(**overrides: Any) -> Any:
    """A fixed-label scoring Router with ``overrides`` applied."""

    fields: dict[str, Any] = {
        "classifier": _scoring(),
        "policy": sf.RoutingPolicy(match="best"),
        "select": "one",
        "candidates": _two(),
    }
    fields.update(overrides)
    return sf.Router(**fields)


def _selector_router(**overrides: Any) -> Any:
    """An LlmSelector Router over ``general`` and ``code`` with ``overrides`` applied."""

    fields: dict[str, Any] = {
        "classifier": sf.LLMClassifier("provider/selector", labels=["general", "code"]),
        "policy": sf.RoutingPolicy(match="exact"),
        "select": "one",
        "candidates": _two(),
    }
    fields.update(overrides)
    return sf.Router(**fields)


def _many(count: int) -> dict[str, dict[str, str]]:
    return {f"label_{i}": {"model": f"provider/m{i}"} for i in range(count)}


def _gate() -> Any:
    selector = sf.LLMClassifier("provider/selector", labels=["a", "b"])
    return sf.Gate(when=sf.label(selector) == "a", then="provider/a", otherwise="provider/b")


def _fusion() -> Any:
    return sf.Fusion(["provider/a", "provider/b"], synthesizer="provider/c")


_DESCRIBED = "Programming requests."
_CHOICE = "Choose the best option."

# id: (construction, exception type, message part); in C1 order: each argument, then the rules.
type Row = tuple[Callable[[], object], type[Exception], str]
ARGUMENTS: dict[str, Row] = {
    "scoring classifier int": (lambda: sf.ScoringClassifier(5), TypeError, "classifier"),  # type: ignore[arg-type]
    "scoring classifier none": (lambda: sf.ScoringClassifier(None), TypeError, "classifier"),  # type: ignore[arg-type]
    "scoring classifier empty": (lambda: sf.ScoringClassifier(""), ValueError, "classifier"),
    "scoring classifier blank": (lambda: sf.ScoringClassifier("  "), ValueError, "classifier"),
    "scoring classifier control": (
        lambda: sf.ScoringClassifier("a\x00b"),
        ValueError,
        "classifier",
    ),
    "instructions int": (lambda: _scoring(instructions=5), TypeError, "instructions="),
    "instructions empty": (lambda: _scoring(instructions=""), ValueError, "instructions="),
    "instructions blank": (lambda: _scoring(instructions=" \n "), ValueError, "instructions="),
    "instructions long": (lambda: _scoring(instructions="x" * 4097), ValueError, "instructions="),
    "match int": (lambda: sf.RoutingPolicy(match=1), TypeError, "match="),  # type: ignore[arg-type]
    "match none": (lambda: sf.RoutingPolicy(match=None), TypeError, "match="),  # type: ignore[arg-type]
    "match case": (lambda: sf.RoutingPolicy(match="Best"), ValueError, "match="),  # type: ignore[arg-type]
    "match other": (lambda: sf.RoutingPolicy(match="any"), ValueError, "match="),  # type: ignore[arg-type]
    "classifier route": (lambda: _router(classifier="provider/laya"), TypeError, "classifier="),
    "classifier model": (lambda: _router(classifier=sf.Model("p/l")), TypeError, "classifier="),
    "classifier policy": (
        lambda: _router(classifier=sf.RoutingPolicy(match="best")),
        TypeError,
        "classifier=",
    ),
    "policy text": (lambda: _router(policy="best"), TypeError, "policy="),
    "policy none": (lambda: _router(policy=None), TypeError, "policy="),
    "select int": (lambda: _router(select=1), TypeError, "select="),
    "select case": (lambda: _router(select="One"), ValueError, "select="),
    "select other": (lambda: _router(select="many"), ValueError, "select="),
    "candidates list": (
        lambda: _router(candidates=[("general", {"model": "p/g"})]),
        TypeError,
        "candidates=",
    ),
    "candidates text": (lambda: _router(candidates="general"), TypeError, "candidates="),
    "candidates none": (lambda: _router(candidates={}), ValueError, "candidates="),
    "candidates 33": (lambda: _router(candidates=_many(33)), ValueError, "candidates="),
    "key int": (lambda: _router(candidates={1: {"model": "p/g"}}), TypeError, "candidate"),
    "key empty": (lambda: _router(candidates={"": {"model": "p/g"}}), ValueError, "candidate"),
    "key 65 bytes": (
        lambda: _router(candidates={"é" * 32 + "a": {"model": "p/g"}}),
        ValueError,
        "candidate",
    ),
    "key control": (
        lambda: _router(candidates={"a\tb": {"model": "p/g"}}),
        ValueError,
        "candidate",
    ),
    "record text": (lambda: _router(candidates={"general": "p/g"}), TypeError, "candidate"),
    "record model int": (
        lambda: _router(candidates={"general": {"model": 5}}),
        TypeError,
        "candidate",
    ),
    "record model gate": (
        lambda: _router(candidates={"general": {"model": _gate()}}),
        TypeError,
        "candidate",
    ),
    "record model fusion": (
        lambda: _router(candidates={"general": {"model": _fusion()}}),
        TypeError,
        "candidate",
    ),
    "record model router": (
        lambda: _router(candidates={"general": {"model": _router()}}),
        TypeError,
        "candidate",
    ),
    "record description int": (
        lambda: _router(classifier=_scoring(instructions=_CHOICE), candidates=_two(description=5)),
        TypeError,
        "description",
    ),
    "record no model": (lambda: _router(candidates={"general": {}}), ValueError, "model"),
    "record extra key": (
        lambda: _router(candidates={"general": {"model": "p/g", "weight": 1}}),
        ValueError,
        "candidate",
    ),
    "record description empty": (
        lambda: _router(classifier=_scoring(instructions=_CHOICE), candidates=_two(description="")),
        ValueError,
        "description",
    ),
    "record description long": (
        lambda: _router(
            classifier=_scoring(instructions=_CHOICE), candidates=_two(description="x" * 1025)
        ),
        ValueError,
        "description",
    ),
    "synthesizer int": (lambda: _router(synthesizer=5), TypeError, "synthesizer="),
    "synthesizer median": (lambda: _router(synthesizer=sf.Median()), TypeError, "synthesizer="),
    "synthesizer concat": (lambda: _router(synthesizer=sf.Concat()), TypeError, "synthesizer="),
    "synthesizer judge pick": (
        lambda: _router(synthesizer=sf.JudgePick("p/j", rubric="best")),
        TypeError,
        "synthesizer=",
    ),
    "synthesizer synthesize": (
        lambda: _router(synthesizer=sf.Synthesize("p/s")),
        TypeError,
        "synthesizer=",
    ),
    "synthesizer gate": (lambda: _router(synthesizer=_gate()), TypeError, "synthesizer="),
    "synthesizer fusion": (lambda: _router(synthesizer=_fusion()), TypeError, "synthesizer="),
    "synthesizer weighted vote": (
        lambda: _router(synthesizer=sf.Vote(weights=[1.0, 2.0])),
        ValueError,
        "synthesizer=",
    ),
    "synthesizer benchmark vote": (
        lambda: _router(synthesizer=sf.Vote(over="benchmark")),
        ValueError,
        "synthesizer=",
    ),
    "quorum bool": (lambda: _router(quorum=True), TypeError, "quorum="),
    "quorum float": (lambda: _router(quorum=1.0), TypeError, "quorum="),
    "quorum text": (lambda: _router(quorum="any"), ValueError, "quorum="),
    "quorum zero": (lambda: _router(quorum=0), ValueError, "quorum="),
    "quorum over": (lambda: _router(quorum=3), ValueError, "quorum="),
    "default int": (lambda: _router(default=5), TypeError, "default="),
    "default gate": (lambda: _router(default=_gate()), TypeError, "default="),
    "candidate optional model": (
        lambda: _router(candidates={"general": {"model": sf.Model("p/g", optional=True)}}),
        ValueError,
        "optional",
    ),
    "candidate named model": (
        lambda: _router(candidates={"general": {"model": sf.Model("p/g", name="g")}}),
        ValueError,
        "name",
    ),
    "default optional model": (
        lambda: _router(default=sf.Model("p/d", optional=True)),
        ValueError,
        "default=",
    ),
    "default named model": (
        lambda: _router(default=sf.Model("p/d", name="d")),
        ValueError,
        "default=",
    ),
    "synthesizer named model": (
        lambda: _router(synthesizer=sf.Model("p/s", name="s")),
        ValueError,
        "synthesizer=",
    ),
    "name int": (lambda: _router(name=5), TypeError, "router name"),
    "name blank": (lambda: _router(name="  "), ValueError, "router name"),
    "name control": (lambda: _router(name="a\x00b"), ValueError, "router name"),
}
CROSS_FIELD: dict[str, Row] = {
    "choice undescribed": (
        lambda: _router(classifier=_scoring(instructions=_CHOICE)),
        ValueError,
        "description",
    ),
    "fixed described": (
        lambda: _router(candidates=_two(description=_DESCRIBED)),
        ValueError,
        "description",
    ),
    "selector missing label": (
        lambda: _selector_router(candidates={"general": {"model": "p/g"}}),
        ValueError,
        "labels",
    ),
    "selector extra label": (
        lambda: _selector_router(candidates={**_two(), "math": {"model": "p/m"}}),
        ValueError,
        "labels",
    ),
    "regex other labels": (
        lambda: _selector_router(classifier=sf.RegexClassifier([("general", "g"), ("math", "m")])),
        ValueError,
        "labels",
    ),
    "best with selector": (
        lambda: _selector_router(policy=sf.RoutingPolicy(match="best")),
        ValueError,
        "match=",
    ),
    "exact with scoring": (
        lambda: _router(policy=sf.RoutingPolicy(match="exact")),
        ValueError,
        "match=",
    ),
    "best select all": (
        lambda: _router(select="all", synthesizer="p/s", quorum="all"),
        ValueError,
        "match=",
    ),
    "one with synthesizer": (lambda: _router(synthesizer="p/s"), ValueError, "select="),
    "one with quorum": (lambda: _router(quorum=1), ValueError, "select="),
    "all without synthesizer": (
        lambda: _selector_router(select="all", quorum="all"),
        ValueError,
        "select=",
    ),
    "all without quorum": (
        lambda: _selector_router(select="all", synthesizer="p/s"),
        ValueError,
        "select=",
    ),
}


@pytest.mark.parametrize("row", list(ARGUMENTS) + list(CROSS_FIELD))
def test_each_c1_row_raises_its_error_naming_the_argument(row: str) -> None:
    construct, error, part = {**ARGUMENTS, **CROSS_FIELD}[row]

    with pytest.raises(error) as caught:
        construct()

    assert type(caught.value) is error, row
    assert part in str(caught.value), (row, str(caught.value))


ORDER: dict[str, Row] = {
    # INVARIANT (C1): arguments are checked in signature order, then the cross-field rules.
    "classifier before policy": (
        lambda: _router(classifier="provider/laya", policy=None),
        TypeError,
        "classifier=",
    ),
    "quorum before default": (lambda: _router(quorum=True, default=5), TypeError, "quorum="),
    "argument before rule": (lambda: _router(quorum=0), ValueError, "quorum="),
    "name before rule": (lambda: _router(name=" ", synthesizer="p/s"), ValueError, "router name"),
}


@pytest.mark.parametrize("row", sorted(ORDER))
def test_the_first_failing_check_in_c1_order_is_reported(row: str) -> None:
    construct, error, part = ORDER[row]

    with pytest.raises(error) as caught:
        construct()

    assert part in str(caught.value), (row, str(caught.value))


def test_the_bounds_accept_their_last_value() -> None:
    choice = _scoring(instructions="x" * 4096)
    # A choice classifier needs every candidate described; the first carries the longest one.
    described = {
        "general": {"model": "provider/general", "description": "d" * 1024},
        "code": {"model": "provider/code", "description": "Code questions."},
    }

    assert len(_router(candidates=_many(32)).candidates) == 32
    assert _router(candidates={"é" * 32: {"model": "p/g"}}).candidates[0][0] == "é" * 32
    assert _router(classifier=choice, candidates=described).candidates[0][2] == "d" * 1024
    assert choice.instructions == "x" * 4096


def test_a_scoring_label_is_never_trimmed_or_folded() -> None:
    router = _router(candidates={" General ": {"model": "p/g"}, "general": {"model": "p/h"}})

    assert [label for label, _, _ in router.candidates] == [" General ", "general"]


def test_candidates_are_stored_in_author_order_with_routes_as_models() -> None:
    router = _selector_router(
        candidates={
            "code": {"model": sf.Model("p/code", prompt="Answer.")},
            "general": {"model": "p/g"},
        }
    )

    assert router.candidates == (
        ("code", sf.Model("p/code", prompt="Answer."), None),
        ("general", sf.Model("p/g"), None),
    )
    assert router.default is None and router.synthesizer is None and router.quorum is None


def test_construction_copies_its_inputs_and_freezes_the_value() -> None:
    record = {"model": "p/g"}
    candidates = {"general": record, "code": {"model": "p/c"}}
    router = _router(candidates=candidates, default="p/d")

    record["model"] = "p/other"
    candidates["math"] = {"model": "p/m"}

    assert router.candidates == (
        ("general", sf.Model("p/g"), None),
        ("code", sf.Model("p/c"), None),
    )
    assert router.default == sf.Model("p/d")
    with pytest.raises(AttributeError):
        router.name = "other"  # type: ignore[misc]
    with pytest.raises(TypeError):
        hash(router)


def test_equal_inputs_give_equal_values() -> None:
    assert _router() == _router()
    assert sf.ScoringClassifier("p/c", instructions="x") == sf.ScoringClassifier(
        "p/c", instructions="x"
    )
    assert sf.RoutingPolicy(match="exact") == sf.RoutingPolicy(match="exact")
    assert _router() != _router(default="p/d")


def test_only_the_router_is_a_recipe_and_only_three_names_are_exported() -> None:
    assert isinstance(_router(), sf.Recipe)
    assert not isinstance(_scoring(), sf.Recipe)
    assert not isinstance(sf.RoutingPolicy(match="best"), sf.Recipe)
    assert {"ScoringClassifier", "RoutingPolicy", "Router"} <= set(sf.__all__)
    assert not hasattr(sf, "RouterCandidate") and not hasattr(sf, "Classifier")
    assert _router().optional is False


def test_an_unnamed_router_is_named_router_whatever_its_candidates() -> None:
    first = _router()
    other = _router(candidates={"x": {"model": "p/x"}, "y": {"model": "p/y"}})

    assert first.name == other.name == "router"
    assert _router(name=" triage ").name == "triage"


def test_an_unnamed_router_compiles_and_rebuilds_under_the_name_router() -> None:
    from screamingface._evaluation.router_topology import rebuilt_router

    router = _selector_router()
    url4 = compile_candidate(router).url4

    assert node(url4)["name"] == "router"
    rebuilt = rebuilt_router(envelope(url4)["definition"], node(url4)["name"])
    assert rebuilt == router
    assert compile_candidate(rebuilt).url4 == url4


@pytest.mark.parametrize(
    "held",
    [
        pytest.param({"synthesizer": sf.Vote()}, id="vote synthesizer"),
    ],
)
def test_a_held_select_all_router_is_authored_but_refused_at_compile(held: dict[str, Any]) -> None:
    # C4 panel hold: a Vote synthesizer stays held until its own panel bytes are approved.
    router = _selector_router(select="all", quorum="all", **held)

    with pytest.raises(ValueError, match="select="):
        compile_candidate(router)


def test_a_numeric_quorum_with_a_default_stays_held_at_compile() -> None:
    router = _selector_router(select="all", synthesizer="p/s", quorum=1, default="p/d")

    with pytest.raises(ValueError, match='default requires quorum="all"'):
        compile_candidate(router)


def test_a_router_is_a_direct_fanout_member() -> None:
    # C18: the first placement leaf accepts this one position below the root.
    router = _router()

    assert sf.Fanout([router, "provider/other"]).members[0] is router


def test_a_chain_of_one_router_is_accepted_when_authored() -> None:
    # C18: the chain ends in the Router, and its last stage takes one.
    router = _router()

    assert sf.Pipeline([router])._stage_values() == (router,)

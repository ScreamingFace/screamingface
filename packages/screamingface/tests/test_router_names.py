"""The names, model-call range and ADMIT input of each sf.Router one compile holds (C4, C18).

FEATURE: Router placement. A Candidate can hold more than one Router, and a Router beside a Fusion,
so a subset Router takes its panel and synthesis numbers from the compile, as a Fusion does.
STORY: as a benchmark author, I put two Routers in one Recipe and read which calls each one made.
WHY the compiler is called directly: this SDK still refuses every Recipe that holds a subset Router
below the root, so no public path reaches a second one yet.
INVARIANT: every expected name and range is written here by hand from C4, never read back.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pytest
from _router_member_fixtures import (
    SIBLING,
    fusion,
    llm_router,
    regex_router,
    scoring_router,
    subset_router,
)
from test_router_subset_vote_metadata import PINS
from url4 import Expression, RelExpr, Source, Text, expr, render, src

import screamingface as sf
from screamingface._evaluation.branch import _calls_range, _deep, _defined_names
from screamingface._evaluation.candidate import _CandidateCompiler
from screamingface._evaluation.router_compile import (
    _admit,
    _router_block,
    compile_router,
    compile_router_member,
)
from screamingface._evaluation.router_names import ROOT, RouterNames

LABELS = ("code", "math", "other")
_REFERENCE = re.compile(r"\$((?:router|panel|synthesis|model|selector|keywords)_[A-Za-z0-9_]*)")


def _llm(*, multi: bool) -> sf.LLMClassifier:
    return sf.LLMClassifier("pick/selector", labels=LABELS, multi=multi)


def _regex(*, multi: bool) -> sf.RegexClassifier:
    return sf.RegexClassifier([(label, label) for label in LABELS], multi=multi)


def _three(classifier: Any, *, best: bool = False, **changes: Any) -> sf.Router:
    """Three candidates, so a per-candidate count differs from every constant of two."""

    fields: dict[str, Any] = {
        "classifier": classifier,
        "policy": sf.RoutingPolicy(match="best" if best else "exact"),
        "select": "one",
        "candidates": {label: {"model": f"pick/{label}"} for label in LABELS},
        "name": "pick",
    }
    return sf.Router(**{**fields, **changes})


def _all(classifier: Any, synthesizer: Any, **changes: Any) -> sf.Router:
    fields = {"select": "all", "synthesizer": synthesizer, "quorum": 1, **changes}
    return _three(classifier, **fields)


def vote_subset(name: str = "votes") -> sf.Router:
    return _all(_llm(multi=True), sf.Vote(), name=name)


def _compiler() -> _CandidateCompiler:
    return _CandidateCompiler(operators=PINS)


def _block(compiler: _CandidateCompiler, number: int) -> Source:
    found = [
        item
        for item in compiler._sources
        if isinstance(item, Source) and item.name == f"router_{number}_block"
    ]
    assert len(found) == 1
    return found[0]


def _calls(block: Source) -> dict[str, RelExpr]:
    return {
        item.name: item.value
        for item in _deep(block)
        if isinstance(item, Source) and item.name and isinstance(item.value, RelExpr)
    }


def _operation(compiler: _CandidateCompiler, identity: str) -> tuple[str, tuple[str, ...]]:
    (found,) = [op for op in compiler._operations if op.id == identity]
    return found.kind, found.depends_on


# --- names ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("make", [subset_router, vote_subset], ids=["model", "vote"])
def test_two_subset_routers_share_no_panel_floor_or_synthesis(
    make: Callable[[str], sf.Router],
) -> None:
    compiler = _compiler()
    compile_router(compiler, make("first"))
    compile_router(compiler, make("second"))

    names = [_defined_names([_block(compiler, number)]) for number in (1, 2)]

    for number, found in enumerate(names, 1):
        own = {f"panel_{number}", f"router_{number}_floor", f"synthesis_{number}"}
        assert own <= found
    # WHY the slots stay equal: member_K is read inside its own panel only, as in a Fusion.
    assert {name for name in names[0] & names[1] if not name.startswith("member_")} == set()


@pytest.mark.parametrize("make", [subset_router, vote_subset], ids=["model", "vote"])
def test_each_subset_router_reads_only_names_it_binds(make: Callable[[str], sf.Router]) -> None:
    compiler = _compiler()
    for name in ("first", "second"):
        compile_router(compiler, make(name))

    for number in (1, 2):
        block = _block(compiler, number)
        read = set(_REFERENCE.findall(render(expr(block, intent=Text("")))))
        assert {f"panel_{number}", f"router_{number}_floor", f"synthesis_{number}"} <= read
        assert read <= _defined_names([block])


@pytest.mark.parametrize(
    ("make", "kind"),
    [(subset_router, "synthesis"), (vote_subset, "combine")],
    ids=["model", "vote"],
)
def test_the_second_synthesis_call_and_its_join_name_the_second_router(
    make: Callable[[str], sf.Router], kind: str
) -> None:
    compiler = _compiler()
    compile_router(compiler, make("first"))
    compile_router(compiler, make("second"))

    call = _calls(_block(compiler, 2))["synthesis_2"]

    assert dict(call.params) == {"binding": "synthesis_2", "router_floor": "router_2"}
    assert "$router_2_floor" in (call.context or "")
    for number in (1, 2):
        assert _operation(compiler, f"op_synthesis_{number}")[0] == kind
        joined = _operation(compiler, f"op_router_{number}")[1]
        assert [item for item in joined if "synthesis" in item] == [f"op_synthesis_{number}"]


def test_a_router_without_a_synthesizer_takes_no_panel_or_synthesis_number() -> None:
    compiler = _compiler()
    compile_router(compiler, llm_router("first"))
    compile_router(compiler, subset_router("second"))

    found = _defined_names([_block(compiler, 2)])

    # C4: the synthesis suffix need not equal the Router's own number.
    assert {"router_2_floor", "panel_1", "synthesis_1"} <= found
    assert not {"panel_2", "synthesis_2"} & found
    assert (compiler._panel_count, compiler._synthesis_count) == (1, 1)


def test_the_node_the_envelope_and_the_calls_state_one_synthesis_name() -> None:
    compiler = _compiler()
    compile_router(compiler, llm_router("first"))
    resolved = compile_router(compiler, subset_router("second"))

    assert resolved.topology is not None and resolved.topology.router is not None
    assert resolved.topology.router.synthesizer == "synthesis_1"
    assert [call.binding for call in resolved.calls][-1] == "synthesis_1"
    admit = _calls(_block(compiler, 2))["router_2_admit"]
    assert isinstance(admit.intent, Text)
    assert '"synthesizer":"synthesis_1"' in admit.intent.value


def test_a_subset_router_and_a_fusion_share_one_count_in_either_order() -> None:
    after = _compiler()
    after._recipe(fusion([SIBLING, "acme/other"], quorum=1))
    compile_router(after, subset_router())
    before = _compiler()
    compile_router(before, subset_router())
    before._recipe(fusion([SIBLING, "acme/other"], quorum=1))

    assert {"panel_2", "synthesis_2", "router_1_floor"} <= _defined_names([_block(after, 1)])
    assert {"panel_1", "synthesis_1", "router_1_floor"} <= _defined_names([_block(before, 1)])
    for compiler in (after, before):
        names = [item.name for item in compiler._sources if isinstance(item, Source)]
        assert len(names) == len(set(names))
        assert (compiler._panel_count, compiler._synthesis_count) == (2, 2)


def test_the_first_router_of_a_compile_has_the_root_names() -> None:
    names, _, _ = _router_block(_compiler(), subset_router())

    assert names == ROOT
    assert (ROOT.panel, ROOT.floor, ROOT.synthesis) == ("panel_1", "router_1_floor", "synthesis_1")


# --- the model-call range -------------------------------------------------------------------------

_MODEL = "pick/synthesis"
RANGES: dict[str, tuple[Callable[[], sf.Router], tuple[int, int]]] = {
    # One classifier model call always runs; an abstention adds nothing, an answer adds one.
    "llm-one": (lambda: _three(_llm(multi=False)), (1, 2)),
    "llm-one-default": (lambda: _three(_llm(multi=False), default="pick/default"), (2, 2)),
    "regex-one": (lambda: _three(_regex(multi=False)), (0, 1)),
    "regex-one-default": (lambda: _three(_regex(multi=False), default="pick/default"), (1, 1)),
    # The scoring classifier answers on its own route, which is no model route.
    "scoring-one": (lambda: _three(sf.ScoringClassifier("pick/scores"), best=True), (0, 1)),
    "scoring-one-default": (
        lambda: _three(sf.ScoringClassifier("pick/scores"), best=True, default="pick/default"),
        (1, 1),
    ),
    # Every one of the three candidates can be selected; a Model synthesizer is one more call.
    "llm-all-model": (lambda: _all(_llm(multi=True), _MODEL), (1, 5)),
    "llm-all-model-default": (
        lambda: _all(_llm(multi=True), _MODEL, quorum="all", default="pick/default"),
        (2, 5),
    ),
    "regex-all-model": (lambda: _all(_regex(multi=True), _MODEL), (0, 4)),
    "regex-all-model-default": (
        lambda: _all(_regex(multi=True), _MODEL, quorum="all", default="pick/default"),
        (1, 4),
    ),
    # A Vote runs no model.
    "llm-all-vote": (lambda: _all(_llm(multi=True), sf.Vote()), (1, 4)),
    "regex-all-vote": (lambda: _all(_regex(multi=True), sf.Vote()), (0, 3)),
}


@pytest.mark.parametrize("case", sorted(RANGES))
def test_a_router_block_registers_its_model_call_range(case: str) -> None:
    make, expected = RANGES[case]
    compiler = _compiler()

    compile_router(compiler, make())

    assert compiler._branch_state().ranges == {"router_1_block": expected}


def test_each_router_registers_its_own_range_and_a_body_adds_them() -> None:
    compiler = _compiler()
    compile_router(compiler, _three(_llm(multi=False)))
    compile_router(compiler, _all(_regex(multi=True), _MODEL))
    call = RelExpr(path="/acme/m", context="$input", intent=Text("Answer"))
    model = src(call, name="model_90", weight=0.0)

    ranges = compiler._branch_state().ranges

    assert ranges == {"router_1_block": (1, 2), "router_2_block": (0, 4)}
    assert _calls_range(compiler._sources, ranges) == (1, 6)
    assert _calls_range([*compiler._sources, model], ranges) == (2, 7)


def test_a_router_in_a_panel_slot_counts_through_its_block() -> None:
    compiler = _compiler()
    member, sources = compile_router_member(compiler, _three(_llm(multi=False)))
    slot = src(expr(*sources, intent=Text(member.reference)), name="member_1", weight=1.0)
    panel = src(expr(slot, intent=Text("")), name="panel_1", weight=0.0)

    assert _calls_range([panel], compiler._branch_state().ranges) == (1, 2)


# --- the ADMIT input ------------------------------------------------------------------------------


def _admit_call(router: sf.Router, *context: str) -> RelExpr:
    source = _admit(_compiler(), RouterNames(), router, *context)
    assert isinstance(source, Source) and isinstance(source.value, RelExpr)
    assert source.name == "router_1_admit"
    return source.value


@pytest.mark.parametrize("make", [llm_router, regex_router, scoring_router, subset_router])
def test_admit_reads_the_case_input_by_default(make: Callable[[], sf.Router]) -> None:
    assert _admit_call(make()).context == "{input: '$input'}"
    assert _admit_call(make()) == _admit_call(make(), "$input")


@pytest.mark.parametrize("context", ["$model_1", "$_sf_recipe_input", "$context_1"])
def test_admit_reads_the_input_its_position_gives(context: str) -> None:
    default, call = _admit_call(llm_router()), _admit_call(llm_router(), context)

    assert call.context == f"{{input: '{context}'}}"
    # INVARIANT (C4): only the input changes; the envelope and the occurrence binding do not.
    assert (call.path, call.intent, call.params) == (default.path, default.intent, default.params)


def test_a_compiled_block_still_admits_the_case_input() -> None:
    compiler = _compiler()
    compile_router(compiler, llm_router())

    block = _block(compiler, 1)
    assert isinstance(block.value, Expression)
    assert _calls(block)["router_1_admit"].context == "{input: '$input'}"

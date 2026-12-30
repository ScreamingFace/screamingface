"""A root sf.Router with select="all" and a sf.Vote synthesizer reads and replays as the GB golden.

FEATURE: sf.Router, root ``select="all"`` Vote slice (Unit 6, C4 and C15). The approved Engine
golden (GB, ``c4``) and the Candidate this SDK writes for it (``candidate``) are pinned bytes. Both
decoders accept the Candidate; the walk takes the synthesizer kind from the ``D`` that rule 4
checked, so the closed C15 node does not change; replay recovers a ``combine`` operation; the
Router rebuilt from ``D``'s pinned ids recompiles byte for byte. A Vote ``D`` with a default, with
``quorum: "all"``, over a call off the combine route, or outside the GB rules is refused at rule 4.
STORY: as a benchmark author, I route a question to every matching candidate, take the most common
answer, and replay the stored url4 as the same Candidate.
"""

from __future__ import annotations

import json
import traceback
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from _combine_contract import read_contract, requires_engine_app
from _router_fixtures import DECODERS, NAME, refusal, replayed, sha256
from _router_mutations import envelope, node, with_body, with_envelope, with_node
from test_router_subset_metadata import POSITIVES, SYNTHESIZER, _sdk_candidate, _selector
from url4 import RelExpr, Source, Text, build

import screamingface as sf
from screamingface._evaluation import router_compile
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import _router_below_root
from screamingface._evaluation.operators import _OperatorCatalog
from screamingface._evaluation.router_ir import definition
from screamingface._evaluation.router_topology import check_router_admit, rebuilt_router
from screamingface._evaluation.topology import _topology_bindings, _topology_from_expression
from screamingface.url4 import _calls, _candidate_expression, _decode_candidate

DATA = json.loads(
    (Path(__file__).parent / "data" / "router_vote_subset_metadata.json").read_text(
        encoding="utf-8"
    )
)
GB = DATA["standalone_vote_subset"]["gb_numeric_two"]
PINS = _OperatorCatalog.from_pinned((stage, op) for stage, op in GB["pins"])
PANEL = "router_1_panel"
DEFINITION = ("has an invalid Router definition", "check_router_admit")
MODEL_CALLS = ("does not match its model calls", "_require_call_kind")
VOTE_CALL = (MODEL_CALLS[0], "_require_router_vote_call")


def vote_router(vote: sf.Vote | None = None, **changes: Any) -> sf.Router:
    """The authored Router of the GB golden; ``changes`` replace its keyword arguments."""

    fields: dict[str, Any] = {
        "classifier": _selector(),
        "policy": sf.RoutingPolicy(match="exact"),
        "select": "all",
        "candidates": {
            label: {"model": sf.Model(f"{model}", params={"max_tokens": 64})}
            for label, model in zip(("general", "code", "math"), GB["expected"]["models"])
        },
        "synthesizer": sf.Vote() if vote is None else vote,
        "quorum": GB["quorum"],
        "name": NAME,
    }
    fields.update(changes)
    return sf.Router(**fields)


def _operations(candidate: Any) -> list[list[object]]:
    return [[op.id, op.kind, op.label, list(op.depends_on)] for op in candidate.operations]


def _vote_record(edit: Callable[[dict[str, Any]], None]) -> Callable[[str], str]:
    def mutate(url4: str) -> str:
        return with_envelope(url4, lambda e: edit(e["definition"]["synthesizer"]), recompute=True)

    return mutate


def _definition(edit: Callable[[dict[str, Any]], None]) -> Callable[[str], str]:
    def mutate(url4: str) -> str:
        return with_envelope(url4, lambda e: edit(e["definition"]), recompute=True)

    return mutate


def _synthesis_call(edit: Callable[[RelExpr], RelExpr]) -> Callable[[str], str]:
    def sources(values: list[Source]) -> list[Source]:
        out = []
        for source in values:
            if source.name == "synthesis_1":
                assert isinstance(source.value, RelExpr)
                source = replace(source, value=edit(source.value))
            out.append(source)
        return out

    return lambda url4: with_body(url4, PANEL, sources)


def _vote_over_a_model_call(url4: str) -> str:
    """The GA Model-subset Candidate whose ``D`` holds GB's Vote synthesizer (kind/route clash)."""

    vote = envelope(GB["candidate"])["definition"]["synthesizer"]
    return with_envelope(url4, lambda e: e["definition"].update(synthesizer=vote), recompute=True)


def _with_signals(call: RelExpr) -> RelExpr:
    # WHY a literal, not a reference: a reference adds a call dependency, which the general
    # dependency check refuses first; the call check must hold the signal key itself.
    assert call.context is not None and call.context.endswith("}")
    return replace(call, context=call.context[:-1] + ", signals: {cost_usd: 'x'}}")


def _model_record(url4: str) -> str:
    model = {"kind": "model", "model": {"model": SYNTHESIZER, "params": {}}}
    model["model"]["prompt"] = None
    return with_envelope(url4, lambda e: e["definition"].update(synthesizer=model), recompute=True)


def _median_spec(call: RelExpr) -> RelExpr:
    assert isinstance(call.intent, Text)
    spec = call.intent.value.replace('"reducer":"vote"', '"reducer":"median"')
    assert spec != call.intent.value
    return replace(call, intent=Text(spec))


# INVARIANT (H1 and E1): every Vote D outside the slice is refused by rule 4, on both readers.
HELD_AT_RULE_4: dict[str, Callable[[str], str]] = {
    "quorum-all": _definition(lambda d: d.update(quorum="all")),
    "default-in-d-only": _definition(
        lambda d: d.update(default={"model": SYNTHESIZER, "prompt": None})
    ),
    "extract-null": _vote_record(lambda s: s.update(extract=None)),
    "normalize-null": _vote_record(lambda s: s.update(normalize=None)),
    "extract-other-rule": _vote_record(lambda s: s["extract"].update(op="last_number@1")),
    "normalize-other-rule": _vote_record(lambda s: s["normalize"].update(op="numeric@1")),
    "extract-args": _vote_record(lambda s: s["extract"].update(args={"x": 1})),
    "normalize-args": _vote_record(lambda s: s["normalize"].update(args={"x": 1})),
}


def test_the_gb_golden_and_the_sdk_candidate_are_the_pinned_bytes() -> None:
    assert sha256(GB["c4"]) == GB["c4_sha256"]
    assert sha256(GB["candidate"]) == GB["candidate_sha256"]
    assert envelope(GB["candidate"])["definition"]["quorum"] == GB["quorum"]


@requires_engine_app
def test_the_pinned_golden_is_the_engine_gb_fixture() -> None:
    assert read_contract("router_subset_gb_numeric_two.url4") == GB["c4"]


def test_the_sdk_candidate_is_the_gb_golden_as_a_root_candidate() -> None:
    assert _sdk_candidate(GB["c4"]) == GB["candidate"]


@pytest.mark.parametrize(
    "vote", [sf.Vote(), sf.Vote(over="last_line@1", normalize="text@1")], ids=["bare", "pinned"]
)
def test_a_vote_router_compiles_to_the_sdk_candidate(vote: sf.Vote) -> None:
    compiled = compile_candidate(vote_router(vote), operators=PINS)

    assert compiled.url4 == GB["candidate"]
    assert compiled.kind == "router"
    assert list(compiled.models) == GB["expected"]["models"]
    assert _operations(compiled) == GB["expected"]["operations"]


def test_both_decoders_accept_the_candidate_and_replay_recovers_it() -> None:
    expected = GB["expected"]

    decoded = _decode_candidate(GB["candidate"])
    back = replayed(GB["candidate"])

    assert (decoded.topology.kind, decoded.topology.binding) == ("router", "router_1_block")
    assert (back.candidate.kind, back.candidate.name) == (expected["kind"], expected["name"])
    assert list(back.candidate.models) == expected["models"]
    assert _operations(back.candidate) == expected["operations"]
    assert list(back.seeded) == expected["seeded"]
    assert [list(pair) for pair in back.pinned] == GB["pins"]


def test_the_walk_reads_the_checked_definition_and_the_node_stays_closed() -> None:
    decoded = _decode_candidate(GB["candidate"])
    unchecked = _topology_from_expression(decoded.candidate)

    leaf = _topology_bindings(decoded.topology)["synthesis_1"].node
    before = _topology_bindings(unchecked)["synthesis_1"].node

    assert (leaf.kind, leaf.role, leaf.name) == ("reducer", "synthesis", NAME)
    assert (before.kind, before.role) == ("model", "synthesis")
    assert set(node(GB["candidate"])) == {"binding", "calls", "kind", "name"}
    assert decoded.topology.router is not None
    assert decoded.topology.router.payload() == node(GB["candidate"])["calls"]


def test_a_rebuilt_vote_router_carries_the_pinned_ids_and_recompiles() -> None:
    value = envelope(GB["candidate"])["definition"]

    rebuilt = rebuilt_router(value, NAME)

    assert isinstance(rebuilt.synthesizer, sf.Vote)
    # INVARIANT (Q-E): the rebuild keeps D's exact ids; an alias sf.Vote() writes the same D.
    assert (rebuilt.synthesizer.over, rebuilt.synthesizer.normalize) == ("last_line@1", "text@1")
    assert rebuilt == vote_router(sf.Vote(over="last_line@1", normalize="text@1"))
    assert definition(rebuilt, operators=PINS) == value
    assert compile_candidate(rebuilt, operators=PINS).url4 == GB["candidate"]


def test_a_vote_definition_needs_the_operator_catalog() -> None:
    with pytest.raises(ValueError, match="operator catalog"):
        definition(vote_router())


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("mode", sorted(HELD_AT_RULE_4))
def test_a_vote_definition_outside_the_slice_is_refused_at_rule_4(mode: str, decoder: str) -> None:
    message, site = refusal(DECODERS[decoder], HELD_AT_RULE_4[mode](GB["candidate"]))

    assert (DEFINITION[0] in message, site) == (True, DEFINITION[1])


def _written_with_a_default() -> str:
    """A Vote url4 whose node, calls and ``D`` all hold one default, as another writer could write.

    WHY lift the hold only to write it: the SDK refuses to author that shape (H1).
    """

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(router_compile, "supports_router", lambda router: True)
        default = vote_router(default=GB["expected"]["models"][0])
        return compile_candidate(default, operators=PINS).url4


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_vote_definition_whose_default_the_node_also_calls_is_refused_at_rule_4(
    decoder: str,
) -> None:
    # WHY this url4: the envelope check refuses a default held by D alone; with the default call
    # in the node too, only rule 4's H1 clause refuses it before the select check.
    message, site = refusal(DECODERS[decoder], _written_with_a_default())

    assert (DEFINITION[0] in message, site) == (True, DEFINITION[1])


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("case", sorted(POSITIVES))
def test_a_vote_definition_over_a_model_call_is_refused_at_rule_4(case: str, decoder: str) -> None:
    mutant = _vote_over_a_model_call(POSITIVES[case]["candidate"])

    message, site = refusal(DECODERS[decoder], mutant)

    assert (DEFINITION[0] in message, site) == (True, DEFINITION[1])


@pytest.mark.parametrize("mode", ["extract-null", "normalize-args", "quorum-all"])
def test_rule_4_itself_refuses_a_vote_definition_outside_the_slice(mode: str) -> None:
    candidate = _candidate_expression(build(HELD_AT_RULE_4[mode](GB["candidate"])))[0]
    topology = _topology_from_expression(candidate)
    routes = {name: call.model for name, call in _calls(candidate).items()}

    with pytest.raises(ValueError) as caught:
        check_router_admit(candidate, topology, routes)

    assert str(caught.value).endswith(DEFINITION[0])
    assert traceback.extract_tb(caught.value.__traceback__)[-1].name == DEFINITION[1]


SYNTHESIS_CALL_EDITS: dict[str, Callable[[str], str]] = {
    "binding-param-only": _synthesis_call(lambda call: replace(call, params=call.params[:1])),
    "floor-of-another-router": _synthesis_call(
        lambda call: replace(call, params=(call.params[0], ("router_floor", "router_2")))
    ),
    "signal-keys-in-context": _synthesis_call(_with_signals),
    "not-a-vote-spec": _synthesis_call(_median_spec),
}


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("mode", sorted(SYNTHESIS_CALL_EDITS))
def test_a_vote_synthesis_call_off_its_shape_is_refused_by_the_call_check(
    mode: str, decoder: str
) -> None:
    message, site = refusal(DECODERS[decoder], SYNTHESIS_CALL_EDITS[mode](GB["candidate"]))

    assert (VOTE_CALL[0] in message, site) == (True, VOTE_CALL[1])


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_model_definition_over_the_combine_call_is_refused_by_the_route_test(
    decoder: str,
) -> None:
    message, site = refusal(DECODERS[decoder], _model_record(GB["candidate"]))

    assert (MODEL_CALLS[0] in message, site) == (True, MODEL_CALLS[1])


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_definition_pin_the_url4_does_not_pin_is_refused_by_the_recompile(
    decoder: str,
) -> None:
    mutant = _vote_record(lambda s: s["extract"].update(op="last_line@2"))(GB["candidate"])

    with pytest.raises(ValueError, match="'last_line@2' is not in this SF Engine's operator"):
        DECODERS[decoder](mutant)


def test_placement_reads_the_vote_subset_as_root_and_each_refusal_without_a_leak() -> None:
    assert _router_below_root(GB["candidate"]) is None
    for mutate in (*HELD_AT_RULE_4.values(), *SYNTHESIS_CALL_EDITS.values()):
        assert _router_below_root(mutate(GB["candidate"])) in (None, "executable")


def _as_pipeline_stage(recipe: dict[str, Any]) -> None:
    stage = dict(recipe)
    recipe.clear()
    recipe.update(binding=stage["binding"], kind="pipeline", name=NAME, named=True, stages=[stage])


def test_a_vote_router_that_ends_a_pipeline_is_accepted_and_chat_still_refuses_it() -> None:
    # C15 rule 2f: these are the bytes of the authored chain of one.
    nested = with_node(GB["candidate"], _as_pipeline_stage)
    chain = sf.Pipeline([vote_router()], name=NAME)

    decoded = _decode_candidate(nested)
    back = replayed(nested)

    assert compile_candidate(chain, operators=PINS).url4 == nested
    assert (decoded.topology.kind, decoded.topology.stages[-1].kind) == ("pipeline", "router")
    assert (back.candidate.kind, back.candidate.name) == ("pipeline", NAME)
    assert list(back.candidate.models) == GB["expected"]["models"]
    assert _operations(back.candidate) == GB["expected"]["operations"]
    assert _router_below_root(nested) == "metadata"

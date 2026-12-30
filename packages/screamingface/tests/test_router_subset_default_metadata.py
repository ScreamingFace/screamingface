"""An authored default on a root Model subset compiles, decodes and replays byte exactly."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import httpx
import pytest
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    MODELS,
    ROUTER_ID,
    Engine,
    Reached,
    _summary,
    client,
    document,
)
from _router_fixtures import BYOM, DECODERS, LABELS, NAME, _three, protocol, refusal, replayed
from _router_mutations import BLOCK, _named, _top, envelope, node, with_envelope
from test_router_subset_metadata import (
    POSITIVES,
    SYNTHESIZER,
    _sdk_candidate,
    _selector,
    _with_default,
)
from url4 import Expression, Iteration, RelExpr, Source

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.router_topology import rebuilt_router

DATA = json.loads(
    (Path(__file__).parent / "data" / "router_subset_default_metadata.json").read_text(
        encoding="utf-8"
    )
)
GD = DATA["gd"]


def _default() -> sf.Model:
    return sf.Model(SYNTHESIZER)


def _gd(default: sf.Model | None = None, *, quorum: int | Literal["all"] = "all") -> sf.Router:
    return sf.Router(
        classifier=_selector(),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates=_three(),
        default=_default() if default is None else default,
        synthesizer=SYNTHESIZER,
        quorum=quorum,
        name=NAME,
    )


def _operations(candidate: object) -> list[list[object]]:
    return [
        [operation.id, operation.kind, operation.label, list(operation.depends_on)]
        for operation in candidate.operations  # type: ignore[attr-defined]
    ]


def test_the_engine_golden_and_sdk_candidate_are_pinned_bytes() -> None:
    assert hashlib.sha256(GD["c4"].encode()).hexdigest() == GD["c4_sha256"]
    assert hashlib.sha256(GD["candidate"].encode()).hexdigest() == GD["candidate_sha256"]
    assert GD["c4_sha256"] == "f567a3529adac2536371f16a88528e718cc25b018ae11dd1dc3a5bb4e531590a"


def test_the_sdk_candidate_is_the_engine_golden_as_a_root_candidate() -> None:
    assert _sdk_candidate(GD["c4"]) == GD["candidate"]


def test_an_authored_default_compiles_to_the_pinned_candidate_and_operation_order() -> None:
    compiled = compile_candidate(_gd())

    assert compiled.url4 == GD["candidate"]
    assert compiled.kind == GD["expected"]["kind"]
    assert list(compiled.models) == GD["expected"]["models"]
    assert _operations(compiled) == GD["expected"]["operations"]
    assert [operation[0] for operation in GD["expected"]["operations"]] == [
        "op_selector_1",
        "op_model_1",
        "op_model_2",
        "op_model_3",
        "op_model_4",
        "op_synthesis_1",
        "op_router_1",
    ]


def test_the_default_source_follows_the_panel_and_join_names_both() -> None:
    block = _named(_top(GD["candidate"]), BLOCK).value
    assert isinstance(block, Expression)
    names = [source.name for source in block.sources if isinstance(source, Source)]

    assert names == [
        "router_1_admit",
        "router_1_open_s",
        "router_1_sel",
        "router_1_decide",
        "router_1_open_p",
        "router_1_panel",
        "router_1_open_d",
        "router_1_d",
        "router_1",
    ]
    panel = _named(block, "router_1_panel").value
    assert isinstance(panel, Iteration)
    assert panel.body.index("synthesis_1") > panel.body.index("router_1_floor")
    join = _named(block, "router_1").value
    assert isinstance(join, RelExpr)
    assert "panel: '$router_1_panel', d: '$router_1_d'" in str(join.context)


def test_both_decoders_accept_the_candidate_and_replay_recovers_exact_operations() -> None:
    expected = GD["expected"]

    for decoder in DECODERS.values():
        decoder(GD["candidate"])
    back = replayed(GD["candidate"])

    assert (back.candidate.kind, back.candidate.name) == (expected["kind"], expected["name"])
    assert list(back.candidate.models) == expected["models"]
    assert _operations(back.candidate) == expected["operations"]
    assert list(back.seeded) == expected["seeded"]
    assert back.candidate.url4 == protocol(GD["candidate"])


def test_a_rebuilt_default_router_recompiles_byte_for_byte() -> None:
    rebuilt = rebuilt_router(envelope(GD["candidate"])["definition"], node(GD["candidate"])["name"])

    assert rebuilt == _gd()
    assert compile_candidate(rebuilt).url4 == GD["candidate"]


@pytest.mark.parametrize("quorum", [1, 2])
def test_a_numeric_quorum_with_a_default_stays_held_in_the_compiler(quorum: int) -> None:
    with pytest.raises(ValueError, match='default requires quorum="all"'):
        compile_candidate(_gd(quorum=quorum))


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("quorum", [1, 2])
def test_a_numeric_quorum_with_a_default_stays_held_in_both_readers(
    quorum: int, decoder: str
) -> None:
    def numeric(value: dict[str, object]) -> None:
        definition = value["definition"]
        assert isinstance(definition, dict)
        definition["quorum"] = quorum

    mutant = with_envelope(GD["candidate"], numeric, recompute=True)

    message, site = refusal(DECODERS[decoder], mutant)

    assert ("numeric-quorum default" in message, site) == (True, "check_router_select")


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_legacy_default_declaration_without_its_source_stays_refused(decoder: str) -> None:
    mutant = _with_default(POSITIVES["ga_all"]["candidate"])

    message, site = refusal(DECODERS[decoder], mutant)

    assert ("Recipe topology does not match its model calls" in message, site) == (
        True,
        "_validate_topology",
    )


@pytest.mark.parametrize(
    "default",
    [
        sf.Model(SYNTHESIZER, params={"temperature": 0.2}),
        sf.Model(SYNTHESIZER, prompt="Answer briefly."),
        sf.Model("google/gemini-2.5-flash"),
    ],
    ids=["params", "prompt", "other-route"],
)
def test_authored_default_shapes_round_trip_through_both_readers(default: sf.Model) -> None:
    router = _gd(default)
    compiled = compile_candidate(router)

    for decoder in DECODERS.values():
        decoder(compiled.url4)
    back = replayed(compiled.url4)
    rebuilt = rebuilt_router(envelope(compiled.url4)["definition"], NAME)

    assert _operations(back.candidate) == _operations(compiled)
    assert back.candidate.models == compiled.models
    assert rebuilt == router
    assert compile_candidate(rebuilt).url4 == compiled.url4


OTHER = "google/gemini-2.5-flash"
SELECTOR = "standin/llm-selector"


def _regex(*, multi: bool) -> sf.RegexClassifier:
    return sf.RegexClassifier(
        [(label, label, {"ignore_case": True}) for label in LABELS], multi=multi
    )


def _llm(route: str = f"{BYOM}/general", labels: tuple[str, ...] = LABELS) -> sf.LLMClassifier:
    return sf.LLMClassifier(route, labels=list(labels), multi=True)


ONE = {"general": {"model": sf.Model(f"{BYOM}/general")}}
THREE = tuple(f"{BYOM}/{label}" for label in LABELS)


@pytest.mark.parametrize(
    ("classifier", "candidates", "default", "synthesizer", "models"),
    [
        (_llm(), _three(), OTHER, SYNTHESIZER, (*THREE, OTHER, SYNTHESIZER)),
        (_llm(SELECTOR), _three(), OTHER, SYNTHESIZER, (*THREE, OTHER, SYNTHESIZER)),
        (_regex(multi=True), _three(), OTHER, SYNTHESIZER, (*THREE, OTHER, SYNTHESIZER)),
        (_regex(multi=False), _three(), OTHER, SYNTHESIZER, (*THREE, OTHER, SYNTHESIZER)),
        (_llm(labels=("general",)), ONE, OTHER, SYNTHESIZER, (THREE[0], OTHER, SYNTHESIZER)),
        (_llm(), _three(seeded_general=True), OTHER, SYNTHESIZER, (*THREE, OTHER, SYNTHESIZER)),
        (_llm(), _three(), SYNTHESIZER, SYNTHESIZER, (*THREE, SYNTHESIZER)),
        (_llm(), _three(), THREE[1], SYNTHESIZER, (*THREE, SYNTHESIZER)),
        (_llm(), _three(), OTHER, THREE[2], (*THREE, OTHER)),
    ],
    ids=[
        "llm",
        "distinct-classifier",
        "regex-multi",
        "regex-one",
        "one-candidate",
        "seeded",
        "default-is-synthesizer",
        "default-is-candidate",
        "synthesizer-is-candidate",
    ],
)
def test_replay_lists_the_compilers_models_in_author_order(
    classifier: sf.LLMClassifier | sf.RegexClassifier,
    candidates: dict[str, dict[str, object]],
    default: str,
    synthesizer: str,
    models: tuple[str, ...],
) -> None:
    """INVARIANT (C15): replay recovers the compiler's models in its order, deduplicated:
    candidates, then the default, then the synthesizer. The classifier is never a model."""

    router = sf.Router(
        classifier=classifier,
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates=candidates,
        default=sf.Model(default),
        synthesizer=synthesizer,
        quorum="all",
        name=NAME,
    )
    compiled = compile_candidate(router)
    back = replayed(compiled.url4)

    assert compiled.models == models
    assert back.candidate.models == compiled.models
    assert _operations(back.candidate) == _operations(compiled)
    assert back.candidate.url4 == protocol(compiled.url4)


class _EvaluationEngine(Engine):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            self.log.append(MODELS)
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [_summary(model) for model in GD["expected"]["models"]],
                },
            )
        return super().__call__(request)


def test_evaluate_compiles_the_authored_default_before_registration() -> None:
    engine = _EvaluationEngine(document(ROUTER_ID, "router-placement-v1"))
    with client(engine) as sdk, pytest.raises(Reached):
        sdk.evaluate(_gd(), benchmark="fixture", progress=False)

    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log.count(CAPABILITIES) == 1
    assert engine.log[-1] == "register"


def test_evaluate_accepts_the_same_default_subset_stored_as_url4() -> None:
    engine = Engine(document(ROUTER_ID, "router-placement-v1"))
    with client(engine) as sdk, pytest.raises(Reached):
        sdk.evaluate(protocol(GD["candidate"]), progress=False)

    assert engine.log == [CAPABILITIES, "register"]

"""A root sf.Router with select="all" and a Model synthesizer compiles to the approved C4 panel.

FEATURE: sf.Router, root ``select="all"`` Model-synthesis slice (Unit 6, C4 and C15). Each case
holds the approved Engine panel golden (``c4``) and the Candidate this SDK writes for it
(``candidate``): the golden as a root Candidate, with only the C15 node and the F1 and F3 intents
added. The compiler writes those bytes, both decoders accept them, replay recovers the operations
and models, and a rebuilt Router recompiles to them byte for byte.
STORY: as a benchmark author, I route a question to every matching candidate, get one synthesized
answer, and replay the stored url4 as the same Candidate.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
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
from _router_fixtures import (
    BYOM,
    DECODERS,
    LABELS,
    NAME,
    _three,
    protocol,
    refusal,
    replayed,
    sha256,
)
from _router_mutations import (
    ADMIT,
    BLOCK,
    RECIPE,
    envelope,
    node,
    with_body,
    with_both_calls,
    with_call,
    with_envelope,
)
from url4 import Expression, RelExpr, Source, Text, build, render

import screamingface as sf
from screamingface._evaluation.candidate import _url4_text, compile_candidate
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_compile import router_label_intent
from screamingface._evaluation.router_definitions import definition_revision
from screamingface._evaluation.router_topology import rebuilt_router
from screamingface.url4 import _decode_candidate

DATA = json.loads(
    (Path(__file__).parent / "data" / "router_recipe_metadata.json").read_text(encoding="utf-8")
)
POSITIVES = DATA["standalone_model_subset"]
SYNTHESIZER = "anthropic/claude-haiku-4-5"
PANEL = "router_1_panel"
RULE_6 = ("does not match its Recipe metadata", "_require_recompiles")


def _selector() -> sf.LLMClassifier:
    return sf.LLMClassifier(
        f"{BYOM}/general", labels=list(LABELS), params={"max_tokens": 16}, multi=True
    )


def _ga(quorum: int | Literal["all"], *, synthesizer: str | sf.Model = SYNTHESIZER) -> sf.Router:
    """The authored Router of the approved GA panel, as ``rebuilt_router`` writes it back."""

    return sf.Router(
        classifier=_selector(),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates=_three(),
        synthesizer=synthesizer,
        quorum=quorum,
        name=NAME,
    )


def _sdk_candidate(c4: str) -> str:
    """The approved C4 golden as the root Candidate this SDK writes.

    The ``question`` source goes and ADMIT reads the Case ``$input``; the panel chain is bound as
    ``router_1_block`` beside its C15 node; then F1 (the envelope in canonical JSON) and F3 (the
    label template). WHY no F4: the golden's prompts already equal the SDK defaults.
    """

    top = build(c4)
    assert isinstance(top, Expression) and render(top) == c4
    (admit,) = [s for s in top.sources if isinstance(s, Source) and s.name == ADMIT]
    assert isinstance(admit.value, RelExpr)
    assert isinstance(admit.value.intent, Text)
    calls = json.loads(admit.value.intent.value)["calls"]
    sources = tuple(s for s in top.sources if getattr(s, "name", None) != "question")
    inner = render(Expression(sources=sources, intent=top.intent))
    inner = inner.replace("q=({input: '$question'})", "q=({input: '$input'})", 1)
    recipe = {"binding": BLOCK, "calls": calls, "kind": "router", "name": NAME}
    payload = {"recipe": recipe, "schema": "screamingface.recipe.v1"}
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    pin = render(build(f"({BLOCK}:0.0:{inner}, {RECIPE}:0.0:'x')!'${BLOCK}'"))
    pin = pin.replace(f"{RECIPE}:0.0:'x'", f"{RECIPE}:0.0:'{text}'")

    def f1(call: RelExpr) -> RelExpr:
        assert isinstance(call.intent, Text)
        return replace(call, intent=Text(canonical_json(json.loads(call.intent.value))))

    def f3(sources: list[Source]) -> list[Source]:
        template = Text(_url4_text(router_label_intent(_selector())))
        return [
            replace(s, value=replace(s.value, intent=template))
            if s.name == "selector_1" and isinstance(s.value, RelExpr)
            else s
            for s in sources
        ]

    return with_body(with_call(pin, ADMIT, f1), "router_1_sel", f3)


def _panel_synthesis(sources: list[Source]) -> list[Source]:
    # This leaves C15's call bindings intact but changes which value synthesis consumes.
    # Recompile must require the verified FLOOR result, as the Engine does.
    out = []
    for source in sources:
        if source.name == "synthesis_1":
            assert isinstance(source.value, RelExpr)
            assert source.value.context is not None
            context = source.value.context.replace("'$router_1_floor'", "'$panel_1'")
            assert context != source.value.context
            source = replace(source, value=replace(source.value, context=context))
        out.append(source)
    return out


def _with_default(url4: str) -> str:
    default = {"model": SYNTHESIZER, "prompt": None, "params": {}}
    edited = with_envelope(url4, lambda e: e["definition"].update(default=default), recompute=True)
    return with_both_calls(edited, lambda calls: calls.update(default="model_4"))


def _with_vote(url4: str) -> str:
    vote = {"kind": "vote", "extract": None, "normalize": None}
    return with_envelope(url4, lambda e: e["definition"].update(synthesizer=vote), recompute=True)


def _with_synthesis_params(url4: str) -> str:
    return with_envelope(
        url4,
        lambda value: value["definition"]["synthesizer"]["model"].update(
            params={"max_tokens": "1"}
        ),
        recompute=True,
    )


# INVARIANT: both readers refuse the held Vote, default, and synthesis parameter variants.
HELD: dict[str, tuple[Callable[[str], str], str, str]] = {
    "default": (_with_default, "selects all candidates", "check_router_select"),
    "vote": (_with_vote, "has an invalid Router definition", "check_router_admit"),
    "synthesis_params": (_with_synthesis_params, "selects all candidates", "check_router_select"),
}


def _operations(candidate) -> list[list[object]]:
    return [[op.id, op.kind, op.label, list(op.depends_on)] for op in candidate.operations]


@pytest.fixture(params=sorted(POSITIVES))
def case(request: pytest.FixtureRequest) -> str:
    return request.param


def test_the_c4_golden_and_the_sdk_candidate_are_the_pinned_bytes(case: str) -> None:
    entry = POSITIVES[case]

    assert sha256(entry["c4"]) == entry["c4_sha256"]
    assert sha256(entry["candidate"]) == entry["candidate_sha256"]
    assert envelope(entry["candidate"])["definition"]["quorum"] == entry["quorum"]


def test_the_sdk_candidate_is_the_c4_golden_as_a_root_candidate(case: str) -> None:
    entry = POSITIVES[case]

    derived = _sdk_candidate(entry["c4"])

    assert derived == entry["candidate"]


def test_the_envelope_names_the_synthesis_call_and_its_revision_recomputes(case: str) -> None:
    value = envelope(POSITIVES[case]["candidate"])

    assert value["calls"] == {
        "candidates": ["model_1", "model_2", "model_3"],
        "classifier": "selector_1",
        "default": None,
        "synthesizer": "synthesis_1",
    }
    assert value["revision"] == definition_revision(value["definition"])
    assert node(POSITIVES[case]["candidate"])["calls"] == value["calls"]


def test_a_ga_router_compiles_to_the_sdk_candidate(case: str) -> None:
    entry = POSITIVES[case]

    compiled = compile_candidate(_ga(entry["quorum"]))

    assert compiled.url4 == entry["candidate"]
    assert compiled.kind == "router"
    assert list(compiled.models) == entry["expected"]["models"]
    assert _operations(compiled) == entry["expected"]["operations"]


def test_both_decoders_accept_the_candidate_and_replay_recovers_it(case: str) -> None:
    url4 = POSITIVES[case]["candidate"]
    expected = POSITIVES[case]["expected"]

    decoded = _decode_candidate(url4)
    back = replayed(url4)

    assert (decoded.topology.kind, decoded.topology.binding) == ("router", BLOCK)
    assert (back.candidate.kind, back.candidate.name) == (expected["kind"], expected["name"])
    assert list(back.candidate.models) == expected["models"]
    assert _operations(back.candidate) == expected["operations"]
    assert list(back.seeded) == expected["seeded"]


def test_a_rebuilt_ga_router_recompiles_byte_for_byte(case: str) -> None:
    url4 = POSITIVES[case]["candidate"]

    rebuilt = rebuilt_router(envelope(url4)["definition"], node(url4)["name"])

    assert rebuilt == _ga(POSITIVES[case]["quorum"])
    assert compile_candidate(rebuilt).url4 == url4


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_synthesis_that_reads_the_panel_is_refused_by_the_recompile(
    case: str, decoder: str
) -> None:
    url4 = POSITIVES[case]["candidate"]
    mutant = with_body(url4, PANEL, _panel_synthesis)
    assert mutant.replace("outputs: '$panel_1'", "outputs: '$router_1_floor'") == url4

    message, site = refusal(DECODERS[decoder], mutant)

    assert (RULE_6[0] in message, site) == (True, RULE_6[1])


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("mode", sorted(HELD))
def test_a_held_mode_of_the_ga_candidate_is_refused_by_its_rule(
    case: str, mode: str, decoder: str
) -> None:
    mutate, part, site = HELD[mode]

    message, raised = refusal(DECODERS[decoder], mutate(POSITIVES[case]["candidate"]))

    assert (part in message, raised) == (True, site)


def test_synthesizer_params_are_refused_in_the_compiler() -> None:
    model = sf.Model(SYNTHESIZER, params={"max_tokens": 1})
    with pytest.raises(ValueError, match='select="all".*no params'):
        compile_candidate(_ga("all", synthesizer=model))


def test_a_custom_synthesis_prompt_round_trips_through_both_readers() -> None:
    prompt = "Combine the answers, keeping '$input' literal."
    router = _ga("all", synthesizer=sf.Model(SYNTHESIZER, prompt=prompt))
    compiled = compile_candidate(router)
    admitted = envelope(compiled.url4)

    assert admitted["definition"]["synthesizer"]["model"]["prompt"] == prompt
    assert admitted["revision"] != envelope(POSITIVES["ga_all"]["candidate"])["revision"]
    assert rebuilt_router(admitted["definition"], NAME) == router
    assert _decode_candidate(compiled.url4).topology.kind == "router"
    assert replayed(compiled.url4).candidate.url4 == protocol(compiled.url4)


class _EvaluationEngine(Engine):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            self.log.append(MODELS)
            models = POSITIVES["ga_all"]["expected"]["models"]
            return httpx.Response(
                200, json={"object": "list", "data": [_summary(m) for m in models]}
            )
        return super().__call__(request)


def test_evaluate_compiles_the_authored_subset_before_registration(case: str) -> None:
    engine = _EvaluationEngine(document(ROUTER_ID))
    with client(engine) as sdk, pytest.raises(Reached):
        sdk.evaluate(_ga(POSITIVES[case]["quorum"]), benchmark="fixture", progress=False)

    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log.count(CAPABILITIES) == 1
    assert engine.log[-1] == "register"


def test_evaluate_accepts_the_same_subset_stored_as_url4(case: str) -> None:
    engine = Engine(document(ROUTER_ID))
    with client(engine) as sdk, pytest.raises(Reached):
        sdk.evaluate(protocol(POSITIVES[case]["candidate"]), progress=False)

    assert engine.log == [CAPABILITIES, "register"]

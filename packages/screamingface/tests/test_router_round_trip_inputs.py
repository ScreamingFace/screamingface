"""A compiled Router decodes and recompiles from its own D; inputs it cannot send fail early.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, C1, C2 and C15 rule 6). ``D`` keeps every
Model param as the text the compiler wrote; the rebuild reads a text back as a number or a boolean
only when that value writes the same text, so both decoders recompile the Router byte for byte. A
scoring classifier route meets the rule every Model route meets, and text that is not valid UTF-8
is refused with a named error before anything compiles.
STORY: as a benchmark author, I compile a Router with the params I wrote, store its url4 and replay
it; a route or a text the Engine cannot read is refused while I am still authoring.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
from collections.abc import Callable
from typing import Any

import pytest
from _router_fixtures import DECODERS
from _router_mutations import envelope, node, with_envelope

import screamingface as sf
from screamingface._evaluation import router_ir
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.router_ir import rebuilt_router
from screamingface.errors import PlanningError

type Params = dict[str, str | int | float | bool]

# Texts a number reading would write back differently: "1e2" reads as 100.0, "-0" as 0.
NUMBER_LIKE_TEXTS = ("1e2", "1.00", "-0", "1E2", "0.10")
# Routes no URL4 expression path can address once one leading "/" is dropped.
NOT_A_PATH = ("/", "//byom/score", "a b", "byom/score?x")
LONE = "Pick \ud800 one."
NOT_UTF8 = "sf.Router definition must be valid UTF-8 text"
# The Router-free controls with string params, compiled on the base: these bytes do not change.
CONTROL_PINS = {
    ("model", "1e2"): "e3833e9570e3b6f2579391c263e0f619e07cd79ab23de24718304938fa94cd74",
    ("model", "1.00"): "6886c14b7c6ff9a705f556e9aa0745ef82d84f8fa9c5ff4f53cba539f6ba024d",
    ("gate", "1e2"): "90c289414800673d3e4cc626d997e35828a37a33a7185f3d0ec35736efa7817c",
    ("gate", "1.00"): "fed644a92dcf4eea8d45a242804c2d5a32997feb1ba53ba1b7c8eed32a99ea68",
}


def _selector_router(
    params: Params,
    *,
    selector: Params | None = None,
    prompt: str | None = None,
    selector_prompt: str | None = None,
) -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier(
            "byom/selector",
            labels=["a", "b"],
            prompt=selector_prompt,
            params=params if selector is None else selector,
        ),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={
            "a": {"model": sf.Model("byom/a", prompt=prompt, params=params)},
            "b": {"model": "byom/b"},
        },
        default=sf.Model("byom/default", params=params),
    )


def _scoring_router(
    route: str,
    *,
    instructions: str | None = None,
    candidates: dict[str, dict[str, object]] | None = None,
) -> sf.Router:
    return sf.Router(
        classifier=sf.ScoringClassifier(route, instructions=instructions),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates=candidates or {"a": {"model": "byom/a"}, "b": {"model": "byom/b"}},
    )


def _rebuilt(url4: str) -> sf.Router:
    return rebuilt_router(envelope(url4)["definition"], node(url4)["name"])


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("text", NUMBER_LIKE_TEXTS)
def test_a_number_like_param_text_passes_both_decoders(text: str, decoder: str) -> None:
    url4 = compile_candidate(_selector_router({"z": text})).url4

    DECODERS[decoder](url4)


@pytest.mark.parametrize("text", NUMBER_LIKE_TEXTS)
def test_the_rebuilt_router_keeps_each_param_text_and_recompiles(text: str) -> None:
    # INVARIANT (rule 6): D holds the text the compiler wrote, and the rebuild gives it back.
    router = _selector_router({"z": text})
    url4 = compile_candidate(router).url4
    definition = envelope(url4)["definition"]

    assert definition["candidates"][0]["model"]["params"] == {"z": text}
    assert definition["default"]["params"] == {"z": text}
    assert definition["classifier"]["model"]["params"] == {"max_tokens": "16", "z": text}
    assert _rebuilt(url4) == router
    assert compile_candidate(_rebuilt(url4)).url4 == url4


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("cap", [16.0, 16, 32])
def test_a_selector_reply_cap_comes_back_as_the_author_wrote_it(cap: float, decoder: str) -> None:
    # 16.0 equals the one-label default 16 in Python, but it is a different text in D.
    router = _selector_router({}, selector={"max_tokens": cap})
    url4 = compile_candidate(router).url4

    DECODERS[decoder](url4)
    assert _rebuilt(url4) == router


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_canonical_param_texts_read_back_as_their_values(decoder: str) -> None:
    # Control: a text a scalar writes reads back as that scalar; any other text stays text.
    typed: Params = {"a": 64, "b": 0.5, "c": True, "d": 1e-05, "e": -2, "j": 10**400}
    kept: Params = {"f": "nan", "g": "inf", "h": "007", "i": "True", "k": "1_000"}
    router = _selector_router({**typed, **kept})
    url4 = compile_candidate(router).url4

    DECODERS[decoder](url4)
    assert _rebuilt(url4) == router
    assert compile_candidate(_rebuilt(url4)).url4 == url4


def test_the_definition_reader_does_not_import_the_public_url4_module() -> None:
    # WHY: the public decoder imports this reader, so the reader stays below it.
    tree = ast.parse(inspect.getsource(router_ir))
    imported = {
        name
        for item in ast.walk(tree)
        for name in (
            [item.module]
            if isinstance(item, ast.ImportFrom)
            else [alias.name for alias in item.names]
            if isinstance(item, ast.Import)
            else []
        )
    }

    assert "screamingface.url4" not in imported


@pytest.mark.parametrize("route", NOT_A_PATH)
def test_a_scoring_route_that_is_no_url4_path_is_refused_like_a_model_route(route: str) -> None:
    with pytest.raises(PlanningError) as scoring:
        compile_candidate(_scoring_router(route))
    with pytest.raises(PlanningError) as model:
        compile_candidate(sf.Model(route))

    assert scoring.value.code == model.value.code == "invalid_model_route"
    assert str(scoring.value) == str(model.value)


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_leading_slash_scoring_route_names_the_same_classifier(decoder: str) -> None:
    # Control: one leading "/" is dropped, as it is from every Model route.
    url4 = compile_candidate(_scoring_router("/byom/score")).url4

    assert url4 == compile_candidate(_scoring_router("byom/score")).url4
    assert envelope(url4)["definition"]["classifier"]["model"] == "byom/score"
    DECODERS[decoder](url4)


def _scoring_route(value: dict[str, Any]) -> None:
    value["definition"]["classifier"]["model"] = "a b"


def _selector_route(value: dict[str, Any]) -> None:
    value["definition"]["classifier"]["model"]["model"] = "a b"


def _candidate_route(value: dict[str, Any]) -> None:
    value["definition"]["candidates"][0]["model"]["model"] = "a b"


STORED_ROUTES: dict[str, tuple[Callable[[], sf.Router], Callable[[dict[str, Any]], None]]] = {
    "scoring": (lambda: _scoring_router("byom/score"), _scoring_route),
    "selector": (lambda: _selector_router({}), _selector_route),
    "candidate": (lambda: _selector_router({}), _candidate_route),
}


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("field", sorted(STORED_ROUTES))
def test_a_stored_route_that_is_no_url4_path_is_refused_on_decode(field: str, decoder: str) -> None:
    # The selector and candidate routes are the controls: the scoring route now fails the same way.
    build, edit = STORED_ROUTES[field]
    url4 = with_envelope(compile_candidate(build()).url4, edit, recompute=True)

    with pytest.raises(PlanningError) as caught:
        DECODERS[decoder](url4)

    assert caught.value.code == "invalid_model_route"


ROUTER_TEXT: dict[str, tuple[Callable[[], object], str]] = {
    "instructions": (
        lambda: sf.ScoringClassifier("byom/score", instructions=LONE),
        "sf.ScoringClassifier instructions= must be valid UTF-8 text",
    ),
    "description": (
        lambda: _scoring_router(
            "byom/score",
            instructions="Pick the best candidate.",
            candidates={"a": {"model": "byom/a", "description": LONE}},
        ),
        "sf.Router candidate 'a' description must be valid UTF-8 text",
    ),
    "scoring label": (
        lambda: _scoring_router("byom/score", candidates={LONE: {"model": "byom/a"}}),
        "a scoring label is 1 to 64 UTF-8 bytes with no control characters",
    ),
}


@pytest.mark.parametrize("field", sorted(ROUTER_TEXT))
def test_router_text_that_is_not_utf8_is_refused_by_name(field: str) -> None:
    build, message = ROUTER_TEXT[field]

    with pytest.raises(ValueError, match=message) as caught:
        build()

    assert caught.type is ValueError


INNER_TEXT: dict[str, Callable[[], sf.Router]] = {
    "candidate prompt": lambda: _selector_router({}, prompt=LONE),
    "candidate param": lambda: _selector_router({"z": LONE}, selector={}),
    "selector prompt": lambda: _selector_router({}, selector_prompt=LONE),
    "regex pattern": lambda: sf.Router(
        classifier=sf.RegexClassifier([("a", LONE, {}), ("b", "b", {})]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"a": {"model": "byom/a"}, "b": {"model": "byom/b"}},
    ),
}


@pytest.mark.parametrize("field", sorted(INNER_TEXT))
def test_model_or_classifier_text_that_is_not_utf8_is_refused_at_compile(field: str) -> None:
    # A Model's or a classifier's own text reaches D unchecked; D's encoding refuses it by name.
    router = INNER_TEXT[field]()

    with pytest.raises(ValueError, match=NOT_UTF8) as caught:
        compile_candidate(router)

    assert caught.type is ValueError


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_non_ascii_text_still_compiles_and_decodes(decoder: str) -> None:
    # Control: only text that is not UTF-8 is refused, never accents, symbols or emoji.
    router = _scoring_router(
        "byom/score",
        instructions="Choisis une option.\nRéponds 🙂",
        candidates={
            "café": {"model": sf.Model("byom/a", prompt="Réponds 🙂"), "description": "Café ☕"},
            "maths": {"model": "byom/b", "description": "Mathématiques ∑"},
        },
    )
    url4 = compile_candidate(router).url4

    DECODERS[decoder](url4)
    assert _rebuilt(url4) == router


def _control(kind: str, text: str) -> sf.Recipe:
    if kind == "model":
        return sf.Model("byom/a", params={"z": text})
    choice = sf.LLMClassifier("byom/s", labels=["a", "b"], params={"z": text})
    return sf.Gate(
        when=sf.label(choice) == "a",
        then=sf.Model("byom/a", params={"z": text}),
        otherwise="byom/b",
    )


@pytest.mark.parametrize(("kind", "text"), sorted(CONTROL_PINS))
def test_router_free_controls_with_string_params_keep_their_bytes(kind: str, text: str) -> None:
    url4 = compile_candidate(_control(kind, text)).url4

    assert hashlib.sha256(url4.encode("utf-8")).hexdigest() == CONTROL_PINS[kind, text]


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("text", ["1e2", "1.00"])
def test_a_model_with_string_params_still_decodes(text: str, decoder: str) -> None:
    DECODERS[decoder](compile_candidate(_control("model", text)).url4)

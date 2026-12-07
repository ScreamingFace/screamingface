"""Shared values of the root Router tests (C1, C15): the seven first-slice Recipes and RED pins.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6). Every Recipe here is the authored value
of one RED pin in ``data/router_recipe_metadata.json``; each pin was written by hand before the
compiler existed, so the compiler output is compared with it (see the metadata tests), not pinned.
"""

from __future__ import annotations

import hashlib
import json
import traceback
from collections.abc import Callable
from pathlib import Path

import pytest
from url4 import expr, render, src, text

import screamingface as sf
from screamingface._evaluation.url4 import _replayed_url4
from screamingface.url4 import _decode_candidate

DATA = json.loads(
    (Path(__file__).parent / "data" / "router_recipe_metadata.json").read_text(encoding="utf-8")
)
BYOM = "byom_0123456789abcdef0123456789abcdef"
LABELS = ("general", "code", "math")
NAME = "triage"


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def protocol(candidate: str) -> str:
    """``candidate`` linked into an evaluation, as the replay decoder reads it."""

    return render(
        expr(
            src(text(candidate), name="candidate", weight=0.0),
            src("/benchmarks/ifeval/revision-1/cases", name="rows", weight=0.0),
            intent=text("$rows"),
        )
    )


def replayed(url4: str):
    return _replayed_url4(protocol(url4))


# The two C15 readers of a stored Candidate: the public decoder and the evaluation replay.
DECODERS: dict[str, Callable[[str], object]] = {
    "public": _decode_candidate,
    "replay": replayed,
}


def refusal(decoder: Callable[[str], object], url4: str) -> tuple[str, str]:
    """The refusal message and the function that raised it (the rule's own site)."""

    with pytest.raises(ValueError) as caught:
        decoder(url4)
    return str(caught.value), traceback.extract_tb(caught.value.__traceback__)[-1].name


def _three(seeded_general: bool = False) -> dict[str, dict[str, object]]:
    def params(label: str) -> dict[str, int]:
        return (
            {"max_tokens": 64, "seed": 7}
            if seeded_general and label == "general"
            else {"max_tokens": 64}
        )

    return {label: {"model": sf.Model(f"{BYOM}/{label}", params=params(label))} for label in LABELS}


def choice_scoring() -> sf.Router:
    return sf.Router(
        classifier=sf.ScoringClassifier(
            "standin/laya-choice",
            instructions="Choose exactly one option that best matches the request.",
        ),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={
            "technical": {
                "model": "standin/model-technical",
                "description": "Programming, debugging, and technical implementation requests.",
            },
            "general": {
                "model": "standin/model-general",
                "description": "General writing, communication, and customer-support requests.",
            },
        },
        name=NAME,
    )


def fixed_scoring_default() -> sf.Router:
    return sf.Router(
        classifier=sf.ScoringClassifier(f"{BYOM}/model_router_v1"),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates=_three(),
        default="anthropic/claude-haiku-4-5",
        name=NAME,
    )


def _llm(classifier: sf.LLMClassifier, *, seeded_general: bool = False) -> sf.Router:
    return sf.Router(
        classifier=classifier,
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates=_three(seeded_general),
        name=NAME,
    )


def llm_selector() -> sf.Router:
    return _llm(sf.LLMClassifier(f"{BYOM}/general", labels=list(LABELS)))


def regex_keywords_named() -> sf.Router:
    rules = [(label, label, {"ignore_case": True}) for label in LABELS]
    return sf.Router(
        classifier=sf.RegexClassifier(rules),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates=_three(),
        name=NAME,
    )


def llm_distinct_classifier_route() -> sf.Router:
    return _llm(sf.LLMClassifier("standin/llm-selector", labels=list(LABELS)))


def llm_seeded_classifier() -> sf.Router:
    return _llm(sf.LLMClassifier(f"{BYOM}/general", labels=list(LABELS), params={"seed": 7}))


def llm_seeded_candidate() -> sf.Router:
    return _llm(sf.LLMClassifier(f"{BYOM}/general", labels=list(LABELS)), seeded_general=True)


CASES: dict[str, Callable[[], sf.Router]] = {
    "choice_scoring": choice_scoring,
    "fixed_scoring_default": fixed_scoring_default,
    "llm_selector": llm_selector,
    "regex_keywords_named": regex_keywords_named,
    "llm_distinct_classifier_route": llm_distinct_classifier_route,
    "llm_seeded_classifier": llm_seeded_classifier,
    "llm_seeded_candidate": llm_seeded_candidate,
}


def model_control() -> sf.Model:
    return sf.Model("standin/model-general")


def gate_control() -> sf.Gate:
    choice = sf.LLMClassifier("standin/laya-choice", labels=["technical", "general"])
    return sf.Gate(
        when=sf.label(choice) == "technical",
        then="standin/model-technical",
        otherwise="standin/model-general",
    )


# INVARIANT (C15): the Router-free controls keep these exact compiled bytes.
CONTROLS: dict[str, Callable[[], sf.Recipe]] = {"model": model_control, "gate": gate_control}

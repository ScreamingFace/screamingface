"""Recipes with a sf.Router before the last stage of a Pipeline, and edits of what they compile to.

FEATURE: Router placement, the stages after a Router (C15 rules 2d to 6d, C18). ``VALID`` holds the
contract's valid Candidates V1 to V8, each with the name and the models it must have. An edit
changes one part of the text or of the metadata, so a negative differs from its positive there only.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, NamedTuple

from _combine_flow_fixtures import flow_operators
from _router_member_fixtures import llm_router, regex_router, scoring_router, subset_router
from _router_mutations import node

import screamingface as sf
from screamingface._evaluation.candidate import _CompiledCandidate, compile_candidate
from screamingface._evaluation.combine_spec import canonical_json

AFTER = "acme/after"
GATE = "URL4 Candidate has invalid Gate topology metadata"


class Case(NamedTuple):
    build: Callable[[], sf.Recipe]
    name: str
    models: tuple[str, ...]


def compile_stage(recipe: sf.Recipe) -> _CompiledCandidate:
    return compile_candidate(recipe, operators=flow_operators())


# --- recipes -------------------------------------------------------------------------------------


def vote_router(name: str = "first") -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier(f"{name}/selector", labels=["code", "math"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"code": {"model": f"{name}/code"}, "math": {"model": f"{name}/math"}},
        synthesizer=sf.Vote(),
        quorum=1,
        name=name,
    )


def default_subset_router(name: str = "first") -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier(f"{name}/selector", labels=["code", "math"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"code": {"model": f"{name}/code"}, "math": {"model": f"{name}/math"}},
        default=f"{name}/default",
        synthesizer=f"{name}/synthesis",
        quorum="all",
        name=name,
    )


def label_gate(prefix: str = "gate", selector: str = "gate/selector") -> sf.Gate:
    choice = sf.LLMClassifier(selector, labels=["code", "math"])
    return sf.Gate(
        when=sf.label(choice) == "code", then=f"{prefix}/code", otherwise=f"{prefix}/math"
    )


def regex_gate(pattern: str) -> sf.Gate:
    choice = sf.RegexClassifier([("hit", pattern)])
    return sf.Gate(when=sf.label(choice) == "hit", then="gate/hit", otherwise="gate/miss")


def skip_block() -> sf.Recipe:
    """A block of two skip-Gate members with one shared selector, closed by a writer."""

    choice = sf.LLMClassifier("gate/selector", labels=["code", "math"])
    members = [
        sf.Gate(when=sf.label(choice) == label, then=f"gate/{label}") for label in ("code", "math")
    ]
    return sf.Fanout(members) >> sf.Synthesize("acme/writer")


def named_tail() -> sf.Pipeline:
    return sf.Pipeline(["acme/b", "acme/c"], name="tail")


def draft_chain(name: str | None = None) -> sf.Pipeline:
    return sf.Pipeline(["acme/a", llm_router(), "acme/b", "acme/c"], name=name)


def block_after() -> sf.Recipe:
    block = sf.Fanout(["acme/b", "acme/c"]) >> sf.Synthesize("acme/writer")
    return subset_router() >> block >> sf.Model(AFTER)


def _models(*routers: str, tail: tuple[str, ...] = (AFTER,)) -> tuple[str, ...]:
    return (*(f"{name}/{label}" for name in routers for label in ("code", "math")), *tail)


# INVARIANT: the names and models are written by hand from the contract, never read from a compile.
# A Router's LLMClassifier is not one of the Candidate's models; the one of a sf.Gate is.
VALID: dict[str, Case] = {
    "v1": Case(lambda: llm_router() >> sf.Model(AFTER), "gate", _models("first")),
    "v2-unnamed": Case(
        draft_chain, "a->gate", ("acme/a", *_models("first", tail=("acme/b", "acme/c")))
    ),
    "v2-named": Case(
        lambda: draft_chain("mine"),
        "mine",
        ("acme/a", *_models("first", tail=("acme/b", "acme/c"))),
    ),
    "v3-two-routers": Case(
        lambda: sf.Pipeline([llm_router(), llm_router("second"), AFTER]),
        "gate",
        _models("first", "second"),
    ),
    "v3-named-tail": Case(
        lambda: llm_router() >> named_tail(), "gate", _models("first", tail=("acme/b", "acme/c"))
    ),
    "v4": Case(
        block_after,
        "gate",
        _models("first", tail=("first/synthesis", "acme/b", "acme/c", "acme/writer", AFTER)),
    ),
    "v5-vote": Case(lambda: vote_router() >> sf.Model(AFTER), "gate", _models("first")),
    "v5-two-votes": Case(
        lambda: sf.Pipeline([vote_router(), vote_router("second"), AFTER]),
        "gate",
        _models("first", "second"),
    ),
    "v6-regex": Case(lambda: regex_router() >> sf.Model(AFTER), "gate", _models("first")),
    "v6-scoring": Case(lambda: scoring_router() >> sf.Model(AFTER), "gate", _models("first")),
    "v7": Case(
        lambda: sf.Pipeline([llm_router(), llm_router("second"), label_gate()]),
        "gate",
        _models("first", "second", tail=("gate/code", "gate/math", "gate/selector")),
    ),
    "v8": Case(
        lambda: default_subset_router() >> sf.Model(AFTER),
        "gate",
        _models("first", tail=("first/default", "first/synthesis", AFTER)),
    ),
}


def stage_url4(name: str) -> str:
    return compile_stage(VALID[name].build()).url4


# --- edits ---------------------------------------------------------------------------------------


def swapped(url4: str, old: str, new: str, count: int = 1) -> str:
    """``url4`` with ``old`` replaced; ``count`` pins how often it stands there."""

    assert (url4.count(old), old != new) == (count, True), old
    return url4.replace(old, new)


def last_stage(recipe: dict[str, Any]) -> dict[str, Any]:
    """The generated Gate node of a ``pipeline`` metadata node."""

    return recipe["stages"][-1]


def gate_specs(url4: str) -> list[str]:
    """The canonical text of each generated Gate's spec, in the order its DECIDE stands."""

    found = []
    start = 0
    while (start := url4.find("/ensemble/branch/v1/decide?", start)) != -1:
        begin = url4.index("!'", start) + 2
        found.append(url4[begin : url4.index("'", begin)])
        start = begin
    return found


def with_spec(url4: str, edit: Callable[[dict[str, Any]], None], *, both: bool = True) -> str:
    """``url4`` with the first Gate spec edited, in DECIDE and JOIN or in DECIDE alone."""

    old = gate_specs(url4)[0]
    value = json.loads(old)
    edit(value)
    new = canonical_json(value)
    assert (url4.count(old), old != new) == (2, True)
    return url4.replace(old, new) if both else url4.replace(old, new, 1)


def without_metadata(url4: str) -> str:
    start = url4.index(", _sf_recipe:0.0:'")
    return url4[:start] + url4[url4.index("')!'", start) + 1 :]


def router_calls(url4: str) -> dict[str, Any]:
    return last_stage(node(url4))["decision"]["calls"]

"""Shared Recipes and url4 edits of a sf.Router that is a member of the root sf.Fusion (C15, C18).

FEATURE: Router placement, the direct root Fusion member. Each edit changes one part of a compiled
Candidate (one panel slot, one ADMIT envelope or one metadata node) and renders it again, so a
negative differs from its positive in exactly the edited part.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Literal

from _router_mutations import RECIPE, _named, _top, _with, with_node
from url4 import Expression, RelExpr, Source, Text, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_definitions import definition_revision

PANEL = "panel_1"
WRITER = "acme/writer"
SIBLING = "acme/sibling"
MEMBER_ROUTE = "/ensemble/router/v1/member"

DEFINITION = "URL4 Candidate has an invalid Router definition"
CALLS = "URL4 Candidate Recipe topology does not match its model calls"
BYTES = "URL4 Candidate does not match its Recipe metadata"
METADATA = "URL4 Candidate has invalid Recipe topology metadata"

type Sources = list[Source]


def llm_router(name: str = "first", *, default: str | None = None, **params: Any) -> sf.Router:
    """Two candidates and an LLM selector; every route names the Router, so no two agree."""

    return sf.Router(
        classifier=sf.LLMClassifier(f"{name}/selector", labels=["code", "math"], params=params),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"code": {"model": f"{name}/code"}, "math": {"model": f"{name}/math"}},
        default=default,
        name=name,
    )


def regex_router(name: str = "first", *, default: str | None = None) -> sf.Router:
    return sf.Router(
        classifier=sf.RegexClassifier([("code", "code"), ("math", "math")]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"code": {"model": f"{name}/code"}, "math": {"model": f"{name}/math"}},
        default=default,
        name=name,
    )


def scoring_router(name: str = "first", *, default: str | None = None) -> sf.Router:
    return sf.Router(
        classifier=sf.ScoringClassifier(f"{name}/scores"),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={"code": {"model": f"{name}/code"}, "math": {"model": f"{name}/math"}},
        default=default,
        name=name,
    )


def subset_router(name: str = "first") -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier(f"{name}/selector", labels=["code", "math"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"code": {"model": f"{name}/code"}, "math": {"model": f"{name}/math"}},
        synthesizer=f"{name}/synthesis",
        quorum=1,
        name=name,
    )


def gate_pipeline() -> sf.Pipeline:
    """A sibling that ends in a Gate with its own LLM selector (P4)."""

    choice = sf.LLMClassifier("gate/selector", labels=["code", "math"])
    gate = sf.Gate(when=sf.label(choice) == "code", then="gate/code", otherwise="gate/math")
    return sf.Pipeline([sf.Model("gate/draft"), gate])


def fusion(
    members: Sequence[str | sf.Recipe],
    writer: str | sf.Recipe = WRITER,
    quorum: int | Literal["all"] = "all",
) -> sf.Recipe:
    return sf.Fanout(members, quorum=quorum) >> sf.Synthesize(writer)


def router_first(quorum: int | Literal["all"] = "all") -> sf.Recipe:
    return fusion([llm_router(), SIBLING], quorum=quorum)


def router_last(quorum: int | Literal["all"] = "all") -> sf.Recipe:
    return fusion([SIBLING, llm_router()], quorum=quorum)


def two_routers(quorum: int | Literal["all"] = "all") -> sf.Recipe:
    return fusion([llm_router("first"), llm_router("second")], quorum=quorum)


ORDERS: dict[str, Callable[[], sf.Recipe]] = {
    "router-model": router_first,
    "model-router": router_last,
    "router-router": two_routers,
}

# INVARIANT (C15, C18): the frozen Candidates of `data/router_member_goldens.json`.
GOLDENS: dict[str, Callable[[], sf.Recipe]] = {
    "router-model-all": router_first,
    "model-router-quorum-1": lambda: router_last(1),
    "router-router-quorum-2": lambda: two_routers(2),
}


def compiled(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe).url4


# --- edits ---------------------------------------------------------------------------------------


def sources_of(value: object) -> Sources:
    assert isinstance(value, Expression)
    found = [item for item in value.sources if isinstance(item, Source)]
    assert len(found) == len(value.sources)
    return found


def with_top(url4: str, edit: Callable[[Sources], Sources]) -> str:
    top = _top(url4)
    return render(replace(top, sources=tuple(edit(sources_of(top)))))


def with_panel(url4: str, edit: Callable[[Sources], Sources]) -> str:
    """``url4`` with the slots of its one root panel edited."""

    top = _top(url4)
    source = _named(top, PANEL)
    panel = source.value
    assert isinstance(panel, Expression)
    changed = replace(panel, sources=tuple(edit(sources_of(panel))))
    return render(_with(top, PANEL, replace(source, value=changed)))


def slot(url4: str, position: int) -> Expression:
    panel = _named(_top(url4), PANEL).value
    assert isinstance(panel, Expression)
    value = _named(panel, f"member_{position}").value
    assert isinstance(value, Expression)
    return value


def with_slot(url4: str, position: int, edit: Callable[[Expression], Expression]) -> str:
    name = f"member_{position}"

    def change(slots: Sources) -> Sources:
        changed = []
        for item in slots:
            if item.name == name:
                assert isinstance(item.value, Expression)
                item = replace(item, value=edit(item.value))
            changed.append(item)
        return changed

    return with_panel(url4, change)


def with_slot_sources(url4: str, position: int, edit: Callable[[Sources], Sources]) -> str:
    return with_slot(
        url4, position, lambda value: replace(value, sources=tuple(edit(sources_of(value))))
    )


def with_slot_intent(url4: str, position: int, intent: str) -> str:
    return with_slot(url4, position, lambda value: replace(value, intent=Text(intent)))


def with_read(url4: str, position: int, **changes: Any) -> str:
    """``url4`` with fields of the member read call in slot ``position`` replaced."""

    def edit(sources: Sources) -> Sources:
        changed = []
        for item in sources:
            if item.name is not None and item.name.endswith("_member"):
                assert isinstance(item.value, RelExpr)
                item = replace(item, value=replace(item.value, **changes))
            changed.append(item)
        return changed

    return with_slot_sources(url4, position, edit)


def with_envelope(
    url4: str, position: int, edit: Callable[[dict[str, Any]], None], *, recompute: bool = False
) -> str:
    """``url4`` with the ADMIT envelope of the Router in slot ``position`` edited."""

    def admit(source: Source) -> Source:
        if source.name is None or not source.name.endswith("_admit"):
            return source
        call = source.value
        assert isinstance(call, RelExpr) and isinstance(call.intent, Text)
        value = json.loads(call.intent.value)
        edit(value)
        if recompute:
            value["revision"] = definition_revision(value["definition"])
        return replace(source, value=replace(call, intent=Text(canonical_json(value))))

    def block(sources: Sources) -> Sources:
        changed = []
        for item in sources:
            if item.name is not None and item.name.endswith("_block"):
                assert isinstance(item.value, Expression)
                inner = tuple(admit(call) for call in sources_of(item.value))
                item = replace(item, value=replace(item.value, sources=inner))
            changed.append(item)
        return changed

    return with_slot_sources(url4, position, block)


def with_calls(url4: str, position: int, edit: Callable[[dict[str, Any]], None]) -> str:
    """The same edit of ``calls`` in the Router's metadata node and in its ADMIT envelope."""

    changed = with_node(url4, lambda recipe: edit(recipe["members"][position - 1]["calls"]))
    return with_envelope(changed, position, lambda value: edit(value["calls"]))


def recipe_node(url4: str) -> dict[str, Any]:
    value = _named(_top(url4), RECIPE).value
    assert isinstance(value, Text)
    return json.loads(value.value)["recipe"]

"""Edits of a compiled root Router Candidate: the C15 negatives and the F1-F4 byte receipt.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6). Each helper changes one part of the
url4 tree (the ``_sf_recipe`` node, the ADMIT envelope, one block call or one gated body) and
renders it again, so a negative differs from its positive in exactly the edited part.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from url4 import Expression, Iteration, RelExpr, Source, Text, build, iterate, render

from screamingface._evaluation.candidate import _url4_text
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.policy import DEFAULT_ANSWER_PROMPT
from screamingface._evaluation.router_compile import router_label_intent
from screamingface._evaluation.router_definitions import definition_revision
from screamingface._surface.selectors import LLMClassifier

BLOCK = "router_1_block"
ADMIT = "router_1_admit"
JOIN = "router_1"
RECIPE = "_sf_recipe"

type Edit = Callable[[dict[str, Any]], None]


def _top(url4: str) -> Expression:
    root = build(url4)
    assert isinstance(root, Expression)
    return root


def _named(expression: Expression, name: str) -> Source:
    (found,) = [s for s in expression.sources if isinstance(s, Source) and s.name == name]
    return found


def _with(expression: Expression, name: str, value: Source) -> Expression:
    sources = tuple(value if getattr(s, "name", None) == name else s for s in expression.sources)
    return replace(expression, sources=sources)


def node(url4: str) -> dict[str, Any]:
    value = _named(_top(url4), RECIPE).value
    assert isinstance(value, Text)
    return json.loads(value.value)["recipe"]


def envelope(url4: str) -> dict[str, Any]:
    block = _named(_top(url4), BLOCK).value
    assert isinstance(block, Expression)
    call = _named(block, ADMIT).value
    assert isinstance(call, RelExpr) and isinstance(call.intent, Text)
    return json.loads(call.intent.value)


def with_node(url4: str, edit: Edit) -> str:
    top = _top(url4)
    source = _named(top, RECIPE)
    assert isinstance(source.value, Text)
    payload = json.loads(source.value.value)
    edit(payload["recipe"])
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return render(_with(top, RECIPE, replace(source, value=Text(text))))


def _source_list(value: Expression) -> list[Source]:
    sources = [s for s in value.sources if isinstance(s, Source)]
    assert len(sources) == len(value.sources)  # a compiled block binds every source
    return sources


def with_block(url4: str, edit: Callable[[list[Source]], list[Source]]) -> str:
    top = _top(url4)
    source = _named(top, BLOCK)
    block = source.value
    assert isinstance(block, Expression)
    changed = replace(block, sources=tuple(edit(_source_list(block))))
    return render(_with(top, BLOCK, replace(source, value=changed)))


# WHY Any: a call edit takes a RelExpr; a body edit (with_body) takes the gated Iteration.
def with_call(url4: str, name: str, edit: Callable[[Any], Any]) -> str:
    def change(sources: list[Source]) -> list[Source]:
        return [replace(s, value=edit(s.value)) if s.name == name else s for s in sources]

    return with_block(url4, change)


def with_envelope(url4: str, edit: Edit, *, recompute: bool = False) -> str:
    """``url4`` with its ADMIT envelope edited and written back as the compiler writes it."""

    def change(call: RelExpr) -> RelExpr:
        assert isinstance(call.intent, Text)
        value = json.loads(call.intent.value)
        edit(value)
        if recompute:
            value["revision"] = definition_revision(value["definition"])
        return replace(call, intent=Text(canonical_json(value)))

    return with_call(url4, ADMIT, change)


def with_both_calls(url4: str, edit: Edit, *, recompute: bool = False) -> str:
    """``url4`` with the same edit of its node ``calls`` and its envelope ``calls``."""

    def calls(value: dict[str, Any]) -> None:
        edit(value["calls"])

    return with_envelope(with_node(url4, calls), calls, recompute=recompute)


def with_body(
    url4: str,
    name: str,
    edit: Callable[[list[Source]], list[Source]],
    intent: str | None = None,
) -> str:
    """``url4`` with the body of its gated iterate ``name`` (and, if given, its intent) edited."""

    def change(iteration: Iteration) -> Iteration:
        parsed = build(f"({iteration.body})!''")
        assert isinstance(parsed, Expression)
        assert iteration.intent is not None
        text = intent if intent is not None else iteration.intent.strip("'")
        rebuilt = iterate(
            iteration.collection,
            body=tuple(edit(_source_list(parsed))),
            intent=Text(text),
            on_error="collect",
        )
        return replace(iteration, body=rebuilt.body, intent=rebuilt.intent)

    return with_call(url4, name, change)


def gated_names(url4: str) -> list[str]:
    block = _named(_top(url4), BLOCK).value
    assert isinstance(block, Expression)
    return [
        s.name
        for s in block.sources
        if isinstance(s, Source) and isinstance(s.value, Iteration) and s.name
    ]


def _f_intent(name: str, intent: str, classifier: object) -> tuple[str, str]:
    """The F rule of one gated call and the intent the compiler writes for it."""

    if name.startswith("keywords_"):
        return "F2", canonical_json(json.loads(intent))
    if name.startswith("selector_"):
        assert isinstance(classifier, LLMClassifier)
        return "F3", _url4_text(router_label_intent(classifier))
    return "F4", _url4_text(DEFAULT_ANSWER_PROMPT)


def f_transform(pin: str, classifier: object) -> tuple[str, Counter[str]]:
    """The RED pin with only F1-F4 applied, and how many intents each changed.

    F1: the ADMIT envelope in canonical JSON. F2: the KEYWORDS spec in canonical JSON.
    F3: the LlmSelector call's label template. F4: each candidate and default call's answer prompt.
    """

    counts: Counter[str] = Counter()

    def rewritten(key: str, call: RelExpr, text: str) -> RelExpr:
        assert isinstance(call.intent, Text)
        if text != call.intent.value:
            counts[key] += 1
        return replace(call, intent=Text(text))

    def admit(call: RelExpr) -> RelExpr:
        assert isinstance(call.intent, Text)
        return rewritten("F1", call, canonical_json(json.loads(call.intent.value)))

    def body(sources: list[Source]) -> list[Source]:
        changed = []
        for source in sources:
            call = source.value
            assert isinstance(call, RelExpr) and isinstance(call.intent, Text) and source.name
            key, intent = _f_intent(source.name, call.intent.value, classifier)
            changed.append(replace(source, value=rewritten(key, call, intent)))
        return changed

    url4 = with_call(pin, ADMIT, admit)
    for name in gated_names(url4):
        url4 = with_body(url4, name, body)
    return url4, counts

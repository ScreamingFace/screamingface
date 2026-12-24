"""A prepared Router's ADMIT reference, proved against its stored row and rebuilt inline (C2, C15).

FEATURE: Router accounting from the retained Router definition (contracts C2, C3, C14, C15). A
prepared Router's ADMIT holds the literal ``router-spec-ref.v1`` intent in place of ``D``, and its
stored result keeps ``D`` as the ``router_definitions`` row for that binding. A reader that holds
the rows rebuilds the inline envelope ``R`` from the row's ``D`` and hands the url4 holding ``R``
to the unchanged inline checks (C15 rules 4 to 6). Those prove Calls, the router binding, the
recomputed revision, the 64 KiB bound of the exact ``R`` and the recompile.
STORY: as a reader of a saved prepared Router run, I get the Router plan its inline twin gives.
INVARIANT: ``D`` comes only from a stored row; nothing here reads a source, a frozen copy or the
network. A bare url4 (no rows) still refuses a prepared Router: only a caller that holds the
stored rows gets the rebuilt url4.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace

from url4 import Binding, Expression, Node, RelExpr, Source, Text, Url4Error, build, render

from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_definitions import definition_digest
from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_ir import (
    ADMIT_ROUTE,
    ENVELOPE_SCHEMA,
    REFERENCE_CONTRACT,
    REFERENCE_KIND,
    REFERENCE_SCHEMA,
)
from screamingface._immutable_json import thaw_json
from screamingface._operation_bindings import OPERATION_BINDING_PARAM
from screamingface.errors import ExecutionError
from screamingface.url4 import _candidate_expression

# The reference members R keeps unchanged (C2); `schema` and `definition_ref` are rewritten.
_LITERAL_KEYS = ("router", "revision", "revision_scheme", "calls")
_UNPROVED = "a prepared Router reference does not prove its stored definition"


def inline_router_url4(kind: str, url4: str, rows: Sequence[Mapping[str, object]]) -> str | None:
    """The url4 whose inline checks prove this Router, or None when no stored row can prove it.

    ``url4`` unchanged when it holds no prepared ADMIT and no row is stored. For a prepared Router,
    the Candidate the inline checks recompile (the embedded one of a linked url4) with each
    reference replaced by its inline envelope ``R``. None when that Candidate's prepared ADMIT
    bindings are not exactly the row bindings, a reference is not the bytes its original carrier
    writes for the row's ``D``, or that Candidate embeds a deeper one the decode would read.
    None too for any other root with a stored row.
    """

    if kind != "router":
        # INVARIANT (C15 rule 4b): a row proves only a root Router. A Fusion's members are inline,
        # so with a row stored the decoders refuse its url4, and it must prove no call unopened.
        return None if rows else url4
    definitions = {str(row["binding"]): thaw_json(row["definition"]) for row in rows}
    try:
        return _rebuilt(url4, definitions)
    except (Url4Error, ExecutionError, ValueError):
        # WHY no error (#2373): an unproved Router has no plan, so every member keeps its row.
        return None


def _rebuilt(url4: str, definitions: Mapping[str, object]) -> str:
    """The recompiled Candidate of ``url4`` with each reference replaced by ``R``.

    ``url4`` itself when that Candidate holds no reference and no row is stored. Raises when a
    stored row does not prove the references (``inline_router_url4``).
    """

    # INVARIANT (C15): the rows prove the Candidate the inline checks recompile (the embedded
    # `candidate` Text of a linked url4), never a reference in another source.
    candidate, _linked = _candidate_expression(build(url4))
    envelopes = _envelopes(candidate, definitions)
    if not envelopes:
        return url4
    # WHY that Candidate alone: the plan reads it, never the linked expression around it.
    rebuilt = render(_with_envelopes(candidate, envelopes))
    # INVARIANT (C15): the decode selects the Candidate of this text again, so the proof holds
    # only when it reads this very Candidate, never one embedded a level deeper.
    if _candidate_expression(build(rebuilt))[1]:
        raise ValueError(_UNPROVED)
    return rebuilt


def _envelopes(tree: Node, definitions: Mapping[str, object]) -> dict[str, str]:
    """Each reference literal's ``R`` text, in the carrier form the inline compiler writes."""

    envelopes: dict[str, str] = {}
    bindings: set[str] = set()
    # WHY no duplicate or extra-parameter check here: the inline checks refuse a block with more
    # than one ADMIT and an ADMIT whose parameters are not exactly its binding (C4).
    for binding, text, literal in _references(tree):
        if binding is None or binding not in definitions:
            raise ValueError(_UNPROVED)
        bindings.add(binding)
        envelopes[text] = canonical_json(_inline_envelope(text, literal, definitions[binding]))
    # INVARIANT (C15 rule 4): the prepared ADMIT bindings are exactly the row bindings, so a row
    # for no ADMIT or for an inline ADMIT, and a prepared ADMIT without a row, prove nothing.
    if bindings != definitions.keys():
        raise ValueError(_UNPROVED)
    return envelopes


def holds_reference(tree: Node) -> bool:
    """Whether an ADMIT in ``tree`` carries a ``router-spec-ref.v1`` reference: the Engine then
    reads the definition it names, by reference (C12: ``router-input-ref-v1``)."""

    return next(_references(tree), None) is not None


def _references(tree: Node) -> Iterator[tuple[str | None, str, Mapping[str, object]]]:
    """Each ADMIT whose literal intent is a ``router-spec-ref.v1`` reference: binding, text, value.

    WHY only the discriminator here: any other intent stays as written, for the inline checks.
    """

    for admit in _admits(tree):
        assert isinstance(admit.intent, Text)
        text = admit.intent.value
        try:
            literal = strict_json(text, "Router envelope")
        except ExecutionError:
            continue
        if isinstance(literal, dict) and literal.get("schema") == REFERENCE_SCHEMA:
            yield dict(admit.params).get(OPERATION_BINDING_PARAM), text, literal


def _admits(node: Node) -> Iterator[RelExpr]:
    """The ADMIT calls with a literal intent, in the sources the Router block compiles to."""

    if isinstance(node, RelExpr):
        if node.path == ADMIT_ROUTE and isinstance(node.intent, Text):
            yield node
    elif isinstance(node, Source | Binding):
        yield from _admits(node.value)
    elif isinstance(node, Expression):
        for item in node.sources:
            yield from _admits(item)


def _inline_envelope(
    text: str, literal: Mapping[str, object], definition: object
) -> dict[str, object]:
    """``R`` for one reference: its literal members, with the row's ``D`` as ``definition``.

    INVARIANT (C15 rules 4 and 6): the literal is byte for byte what its original carrier writes
    for this ``D``: the closed six-key form, the closed three-key reference, and the digest derived
    from ``D``, never copied from the url4. So an extra, missing or misspelled member, a stale
    digest, a digest equal to the revision and non-canonical bytes each prove nothing.
    """

    members = {key: literal.get(key) for key in _LITERAL_KEYS}
    reference = {
        "contract": REFERENCE_CONTRACT,
        "kind": REFERENCE_KIND,
        "sha256": definition_digest(definition),
    }
    if canonical_json({**members, "schema": REFERENCE_SCHEMA, "definition_ref": reference}) != text:
        raise ValueError(_UNPROVED)
    return {**members, "schema": ENVELOPE_SCHEMA, "definition": definition}


def _with_envelopes(node: Node, envelopes: Mapping[str, str]) -> Node:
    """``node`` with each reference literal replaced by its ``R`` text; all else as parsed."""

    result = node
    if isinstance(node, RelExpr):
        if node.path == ADMIT_ROUTE and isinstance(node.intent, Text):
            text = envelopes.get(node.intent.value)
            result = node if text is None else replace(node, intent=Text(text))
    elif isinstance(node, Source | Binding):
        result = replace(node, value=_with_envelopes(node.value, envelopes))
    elif isinstance(node, Expression):
        result = replace(
            node, sources=tuple(_with_envelopes(item, envelopes) for item in node.sources)
        )
    return result


__all__: list[str] = []

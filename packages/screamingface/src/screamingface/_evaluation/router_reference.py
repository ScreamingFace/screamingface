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

from collections.abc import Mapping, Sequence

from url4 import Expression, Node, Source, Url4Error, build, render

from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_admits import references, with_admits
from screamingface._evaluation.router_definitions import check_router_definitions, definition_digest
from screamingface._evaluation.router_ir import (
    ENVELOPE_SCHEMA,
    REFERENCE_CONTRACT,
    REFERENCE_KIND,
    REFERENCE_SCHEMA,
)
from screamingface._evaluation.topology import (
    _SOURCE_NAME,
    _has_router,
    _topology_from_expression,
)
from screamingface._immutable_json import thaw_json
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
    None too for rows ``check_router_definitions`` refuses, for any root but a Router, or a
    Fusion or a Pipeline with a stored row, and for a root whose own kind is not ``kind``.
    """

    # INVARIANT (C15 rules 4b, 4g): a row proves a root Router, a Router member of the root Fusion
    # or a Router stage of the root Pipeline. The decoders refuse it for any other root, a Gate with
    # a Router branch included, so there it must prove no call unopened.
    if kind != "router" and (kind not in ("fusion", "pipeline") or not rows):
        return None if rows else url4
    try:
        return _rebuilt(kind, url4, _definitions(rows))
    except (Url4Error, ExecutionError, ValueError):
        # WHY no error (#2373): an unproved Router has no plan, so every member keeps its row.
        return None


def _definitions(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """The ``D`` of each binding, from rows checked as the result reader checks them.

    INVARIANT (C3, C15): a ``D`` proves a reference only as part of a valid row, so a direct caller
    gets no url4 from a stale revision, or from the last of two rows for one binding.
    """

    if not rows:
        return {}  # WHY: an inline Router stores no row, and the check refuses an empty list.
    checked = check_router_definitions([thaw_json(row) for row in rows], "router_definitions")
    return {row["binding"]: row["definition"] for row in checked}


def _is_routed_root(kind: str, candidate: Expression) -> bool:
    """Whether the root of the Recipe metadata has this ``kind`` and is or holds a Router.

    INVARIANT (C15 rules 4b, 4g): a root of another kind contradicts ``kind``, so a row proves
    nothing there. A Gate is never one of these kinds, whichever branch holds its Router.
    WHY a Router or a Fusion passes without metadata: the text states no root to contradict, and
    the inline checks refuse it, so it gets no plan.
    """

    named = any(
        isinstance(item, Source) and item.name == _SOURCE_NAME for item in candidate.sources
    )
    if not named:
        return kind != "pipeline"
    topology = _topology_from_expression(candidate)
    return topology.kind == kind and _has_router(topology)


def _rebuilt(kind: str, url4: str, definitions: Mapping[str, object]) -> str:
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
    if not _is_routed_root(kind, candidate):
        raise ValueError(_UNPROVED)
    # WHY that Candidate alone: the plan reads it, never the linked expression around it.
    rebuilt = render(with_admits(candidate, lambda _binding, text: envelopes.get(text, text)))
    # INVARIANT (C15): the decode selects the Candidate of this text again, so the proof holds
    # only when it reads this very Candidate, never one embedded a level deeper.
    if _candidate_expression(build(rebuilt))[1]:
        raise ValueError(_UNPROVED)
    return rebuilt


def _envelopes(tree: Node, definitions: Mapping[str, object]) -> dict[str, str]:
    """Each reference literal's ``R`` text, in the carrier form the inline compiler writes."""

    envelopes: dict[str, str] = {}
    bindings: set[str] = set()
    # WHY no extra-parameter check here: the inline checks refuse an ADMIT whose parameters are not
    # exactly its binding (C4).
    for binding, text, literal in references(tree):
        if binding is None or binding not in definitions:
            raise ValueError(_UNPROVED)
        # INVARIANT (C15 rule 4): one row proves one ADMIT, and the rewrite finds an ADMIT by its
        # literal, so neither a binding nor a literal repeats.
        if binding in bindings or text in envelopes:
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

    return next(references(tree), None) is not None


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


__all__: list[str] = []

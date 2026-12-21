"""The C15 stored-Recipe reader: a prepared Router ADMIT proved by its trusted stored row.

FEATURE: Unit 6, contracts C2, C3, C15 and C16. A prepared Router's ADMIT holds the
literal ``screamingface.router-spec-ref.v1`` intent, and its stored result keeps ``D`` as the
``router_definitions`` row for that binding. A caller that read those rows from a stored result
passes them to the url4 readers (the public decoder and the evaluation replay), which then:

- rule 4: prove the exact prepared ADMIT binding set and the literal's carrier bytes against the
  row's ``D``, and run the unchanged inline checks on the ``R`` rebuilt from it
  (``stored_envelope``);
- rule 6: recompile the Router rebuilt from ``D`` and write its ADMIT in the original reference
  carrier before the byte comparison (``with_reference_carriers``).

STORY: as a reader of a saved prepared Router run, I get the Recipe and the replay plan its inline
twin gives, and the stored reference stays as it was saved.
INVARIANT: ``D`` comes only from a stored row; nothing here reads a source, a frozen copy or the
network. A reader with no rows never comes here, so a bare url4 still refuses a prepared Router.
INVARIANT: this module never imports ``url4.py``, which imports it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, cast

from url4 import Binding, Expression, Node, RelExpr, Source, Text, build, render

from screamingface._evaluation.router_carrier import (
    REFERENCE_MEMBERS,
    carrier_text,
    reference_carrier,
)
from screamingface._evaluation.router_definitions import check_router_definitions
from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_ir import ADMIT_ROUTE, ENVELOPE_SCHEMA
from screamingface._immutable_json import thaw_json

_UNPROVED = "a stored Router row does not prove this prepared ADMIT"


def stored_envelope(
    text: str, literal: object, join: str, rows: Sequence[Mapping[str, object]]
) -> dict[str, Any]:
    """Rule 4 for a prepared ADMIT: the inline ``R`` its stored row proves.

    ``text`` is the ADMIT's literal intent, ``literal`` its strict JSON value and ``join`` its
    binding. Raises ``ValueError`` (or the rows' ``ExecutionError``) when the rows do not prove it;
    the caller runs the unchanged inline checks on the ``R`` returned.
    """

    # WHY the rows are checked again: this proof leans on their shape (each binding once, in
    # order; a revision that recomputes from ``D``), so it never trusts a caller to have checked.
    checked = check_router_definitions([thaw_json(row) for row in rows], "router_definitions")
    stored = {row["binding"]: row for row in checked}
    # INVARIANT (C15 rule 4): the row bindings are exactly the prepared ADMIT bindings. The root
    # slice has one ADMIT, so a row for another binding or an extra row proves nothing; a row for
    # an inline ADMIT fails the carrier bytes below.
    if stored.keys() != {join} or not isinstance(literal, dict):
        raise ValueError(_UNPROVED)
    row = stored[join]
    value = cast("dict[str, object]", literal)
    members = {key: value.get(key) for key in REFERENCE_MEMBERS}
    envelope = {**members, "schema": ENVELOPE_SCHEMA, "definition": row["definition"]}
    # INVARIANT (C15 rules 4 and 6): the literal is byte for byte the reference carrier of this R.
    # That is the closed six-key form and the closed three-key reference. Its digest is D's raw C3
    # digest, derived here: never the revision, never copied from the url4. Order and escapes are
    # canonical. The row names the literal's revision, so the inline checks recompute both from D.
    if value.get("revision") != row["revision"] or reference_carrier(envelope) != text:
        raise ValueError(_UNPROVED)
    # C16: the exact R bytes, as the inline carrier writes them, stay within 64 KiB.
    carrier_text(envelope)
    return envelope


def with_reference_carriers(url4: str) -> str:
    """Rule 6: the compiled inline Candidate ``url4`` with each ADMIT in its reference carrier.

    WHY from the compiled ``R``: the digest comes from the ``D`` the compiler wrote, so the stored
    bytes are re-derived from ``D`` and the node name, never trusted.
    """

    return render(_referenced(build(url4)))


def _referenced(node: Node) -> Node:
    result = node
    if isinstance(node, RelExpr):
        if node.path == ADMIT_ROUTE and isinstance(node.intent, Text):
            envelope = cast("dict[str, Any]", strict_json(node.intent.value, "Router envelope"))
            result = replace(node, intent=Text(reference_carrier(envelope)))
    elif isinstance(node, Source | Binding):
        result = replace(node, value=_referenced(node.value))
    elif isinstance(node, Expression):
        result = replace(node, sources=tuple(_referenced(item) for item in node.sources))
    return result


__all__ = ["stored_envelope", "with_reference_carriers"]

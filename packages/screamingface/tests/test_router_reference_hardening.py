"""The accounting rebuild checks its stored rows itself, and the ADMIT walk enters a collection.

FEATURE: prepared Router read-back (contracts C2, C3, C12, C15). ``inline_router_url4`` replaces a
reference by the ``D`` of a stored row. A caller that did not read the rows through a result reader
must not get a url4 from rows that reader refuses.
INVARIANT: a row that proves nothing gives ``None``, as every other unproved Router does there: it
never raises and never gives a rebuilt url4.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_member_fixtures import compiled, regex_router, slot, subset_router
from _stored_member_fixtures import (
    Row,
    Stored,
    admit_text,
    reference_text,
    stored,
    stored_case,
    with_admit,
)
from url4 import Expression, build, expr, iterate, render, src, text

from screamingface._evaluation.capability_requirements import ROUTER_INPUT_REF, chat_capabilities
from screamingface._evaluation.router_reference import holds_reference, inline_router_url4
from screamingface._evaluation.router_stored import rows_name_references, with_reference_carriers
from screamingface._immutable_json import freeze_json


def _without(row: Row, key: str) -> Row:
    return {name: value for name, value in row.items() if name != key}


# Each edit of the two valid rows of ``both``. The definition of each binding stays readable.
BAD_ROWS: dict[str, Callable[[Row, Row], list[Any]]] = {
    "unsorted": lambda one, two: [two, one],
    "repeated": lambda one, two: [one, one, two],
    "another-definition-then-the-right-one": lambda one, two: [
        {**two, "binding": "router_1"},
        one,
        two,
    ],
    "revision-of-another-definition": lambda one, two: [{**one, "revision": two["revision"]}, two],
    "revision-not-a-digest": lambda one, two: [{**one, "revision": "sha256:0"}, two],
    "extra-key": lambda one, two: [{**one, "note": "x"}, two],
    "no-revision": lambda one, two: [_without(one, "revision"), two],
    "no-definition": lambda one, two: [_without(one, "definition"), two],
    "no-binding": lambda one, two: [_without(one, "binding"), two],
    "not-an-object": lambda one, two: ["router_1", two],
}


@pytest.mark.parametrize("name", BAD_ROWS)
def test_a_direct_call_refuses_rows_the_result_reader_refuses(name: str) -> None:
    value = stored_case("both")
    one, two = value.rows

    assert inline_router_url4("fusion", value.url4, [one, two]) == value.inline
    assert inline_router_url4("fusion", value.url4, BAD_ROWS[name](one, two)) is None


@pytest.mark.parametrize("name", ["repeated", "revision", "extra-key", "no-definition"])
def test_a_root_router_refuses_them_too(name: str) -> None:
    value = stored(compiled(regex_router()), ["router_1"])
    row = value.rows[0]
    rows = {
        "repeated": [row, row],
        "revision": [{**row, "revision": "sha256:" + "0" * 64}],
        "extra-key": [{**row, "note": "x"}],
        "no-definition": [_without(row, "definition")],
    }[name]

    assert inline_router_url4("router", value.url4, value.rows) == value.inline
    assert inline_router_url4("router", value.url4, rows) is None


def test_valid_rows_are_read_frozen_or_plain_and_no_row_needs_no_check() -> None:
    value = stored(compiled(regex_router()), ["router_1"])
    frozen: Any = freeze_json(value.rows, "router_definitions")

    # A CandidateResult holds its rows frozen.
    assert inline_router_url4("router", value.url4, frozen) == value.inline
    assert inline_router_url4("router", value.inline, []) == value.inline
    assert inline_router_url4("router", value.url4, []) is None
    assert inline_router_url4("model", value.inline, []) == value.inline


def _defined(edit: Callable[[dict[str, Any]], None]) -> Stored:
    """A subset Router whose ``D`` is edited, with the reference, the digest and the row all made
    for the edited ``D``: only the rules of ``D`` itself can tell it from a valid one."""

    inline = compiled(subset_router())
    envelope = json.loads(admit_text(inline, "router_1"))
    edit(envelope["definition"])
    envelope["revision"] = root._row(envelope["definition"])["revision"]
    return stored(with_admit(inline, "router_1", root._carrier(envelope)), ["router_1"])


BAD_DEFINITIONS: dict[str, Callable[[dict[str, Any]], None]] = {
    "extra-key": lambda d: d.update(note="x"),
    "missing-key": lambda d: d.pop("default"),
    "repeated-label": lambda d: d["candidates"].append(d["candidates"][0]),
    "quorum-over-the-candidates": lambda d: d.update(quorum=9),
    "named-profile-policy": lambda d: d.update(policy={"type": "unique-argmax-v1"}),
}


@pytest.mark.parametrize("name", BAD_DEFINITIONS)
def test_a_definition_that_breaks_its_own_rules_proves_nothing(name: str) -> None:
    value = _defined(BAD_DEFINITIONS[name])

    assert inline_router_url4("router", value.url4, value.rows) is None


def test_another_valid_definition_still_proves_its_reference() -> None:
    value = _defined(lambda d: d["candidates"][0]["model"].update(model="acme/changed"))

    assert "acme/changed" in value.inline
    assert inline_router_url4("router", value.url4, value.rows) == value.inline


def _twice(value: Stored, literal: str) -> str:
    """``value.url4`` with a second ADMIT of ``router_1``, its intent ``literal``, in a loop."""

    tree, second = build(value.url4), build(with_admit(value.url4, "router_1", literal))
    assert isinstance(tree, Expression) and isinstance(second, Expression)
    loop = iterate("$rows", body=list(second.sources), intent=text("$router_1_block"))
    extra = [src(text("[1]"), name="rows"), src(loop, name="extra")]
    return render(expr(*tree.sources, *extra, intent=tree.intent))


@pytest.mark.parametrize("same_text", [True, False])
def test_two_prepared_admits_of_one_binding_prove_nothing(same_text: bool) -> None:
    value = stored(compiled(regex_router()), ["router_1"])
    literal = json.loads(reference_text(value.inline, "router_1"))
    if not same_text:
        # Still a well-formed reference to the row's D, so the binding alone is repeated.
        literal["calls"] = {**literal["calls"], "note": "x"}

    url4 = _twice(value, root._carrier(literal))

    assert url4.count("router-spec-ref.v1") == 2
    assert inline_router_url4("router", url4, value.rows) is None


def test_two_bindings_with_one_literal_prove_nothing() -> None:
    # Both Routers have one D, so the digest cannot tell whose literal it is.
    value = stored_case("one-definition-twice")
    url4 = with_admit(value.url4, "router_2", admit_text(value.url4, "router_1"))

    assert inline_router_url4("fusion", value.url4, value.rows) == value.inline
    assert inline_router_url4("fusion", url4, value.rows) is None


# --- an ADMIT in the collection of an iterate -----------------------------------------------------


def _collected(url4: str) -> str:
    """The whole of ``url4`` as the collection of an ``iterate`` whose body holds no Router."""

    tree = build(url4)
    assert isinstance(tree, Expression)
    loop = iterate(tree, body=[src(text("x"), name="b")], intent=text("$b"))
    return render(expr(src(loop, name="loop"), intent=text("$loop")))


def _split(url4: str) -> str:
    """The slot of ``router_1`` as the collection and the slot of ``router_2`` as the body."""

    body = slot(url4, 2)
    loop = iterate(slot(url4, 1), body=list(body.sources), intent=text("$router_2_block"))
    return render(expr(src(loop, name="loop"), intent=text("$loop")))


def test_a_reference_in_a_collection_is_found() -> None:
    value = stored_case("both")
    prepared, inline = _collected(value.url4), _collected(value.inline)

    assert holds_reference(build(prepared))
    assert not holds_reference(build(inline))


def test_a_chat_call_with_a_reference_in_a_collection_asks_for_the_capability() -> None:
    # The root is an inline Router, so only the extra source can hold a reference.
    value = stored(compiled(regex_router()), ["router_1"])
    root_tree = build(value.inline)
    assert isinstance(root_tree, Expression)

    def beside(url4: str) -> str:
        extra = build(_collected(url4))
        assert isinstance(extra, Expression)
        return render(expr(*root_tree.sources, *extra.sources, intent=root_tree.intent))

    assert ROUTER_INPUT_REF in chat_capabilities(beside(value.url4))
    assert chat_capabilities(beside(value.inline)) == chat_capabilities(value.inline)
    assert ROUTER_INPUT_REF not in chat_capabilities(value.inline)


@pytest.mark.parametrize("place", [_collected, _split])
def test_the_rows_must_name_the_references_of_a_collection(place: Callable[[str], str]) -> None:
    value = stored_case("both")
    prepared, (one, two) = place(value.url4), value.rows
    other = {**two, "binding": "router_3"}

    assert rows_name_references(build(prepared), [one, two])
    # A row short, another binding, and a valid row that no ADMIT names.
    for rows in ([one], [two], [one, other], [one, two, other]):
        assert not rows_name_references(build(prepared), rows)
        assert inline_router_url4("fusion", prepared, rows) is None


@pytest.mark.parametrize("place", [_collected, _split])
def test_both_carriers_of_a_collection_are_rewritten_in_place(place: Callable[[str], str]) -> None:
    value = stored_case("both")
    prepared, inline = place(value.url4), place(value.inline)

    # Every other byte stays, the body included.
    assert prepared != inline
    assert inline_router_url4("fusion", prepared, value.rows) == inline
    assert with_reference_carriers(inline) == prepared


def test_only_the_named_binding_of_a_collection_takes_the_reference_carrier() -> None:
    both, first = stored_case("both"), stored_case("prepared-then-inline")

    assert with_reference_carriers(_split(both.inline), {"router_1"}) == _split(first.url4)

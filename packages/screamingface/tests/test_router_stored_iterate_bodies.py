"""The ADMIT walk enters ``iterate`` bodies, for the binding set, the carriers and C12.

FEATURE: prepared-in-Fusion read-back (C12, C15 rule 4b). An ``iterate`` keeps its body as text, so
a walk over nodes alone would miss a Router definition reference the Engine would read there.
INVARIANT: this finds and rewrites an ADMIT only. No decoder accepts a Router in such a body.
"""

from __future__ import annotations

import pytest
from _router_fixtures import refusal
from _router_member_fixtures import DEFINITION, compiled, llm_router
from _stored_member_fixtures import Stored, plain_fusion, stored
from url4 import Expression, Iteration, Source, build, expr, iterate, render, src, text

from screamingface._evaluation.capability_requirements import ROUTER_INPUT_REF, chat_capabilities
from screamingface._evaluation.router_admits import with_admits
from screamingface._evaluation.router_reference import holds_reference, inline_router_url4
from screamingface._evaluation.router_stored import with_reference_carriers
from screamingface.url4 import _decode_candidate


def _router(name: str = "first") -> Stored:
    return stored(compiled(llm_router(name)), ["router_1"])


def _looped(url4: str, *, depth: int = 1) -> str:
    """The sources of ``url4`` as the body of ``depth`` nested iterates, beside a plain source."""

    root = build(url4)
    assert isinstance(root, Expression)
    sources = root.sources
    for level in range(depth):
        body = tuple(sources)
        loop = iterate("$rows", body=body, intent=text("$router_1_block"), on_error="fail")
        sources = (src(text("[1]"), name="rows"), src(loop, name=f"loop_{level}"))
    return render(expr(*sources, intent=text("$loop_0")))


@pytest.mark.parametrize("depth", [1, 2])
def test_a_reference_in_an_iterate_body_is_found(depth: int) -> None:
    value = _router()

    assert holds_reference(build(_looped(value.url4, depth=depth)))
    assert not holds_reference(build(_looped(value.inline, depth=depth)))


@pytest.mark.parametrize("depth", [1, 2])
def test_both_carriers_of_an_iterate_body_are_rewritten_in_place(depth: int) -> None:
    value = _router()
    inline, prepared = (_looped(item, depth=depth) for item in (value.inline, value.url4))

    # Every other byte of the body, its intent and its directives stays.
    assert with_reference_carriers(inline) == prepared != inline
    assert inline_router_url4("router", prepared, value.rows) == inline


@pytest.mark.parametrize("kind", ["router", "fusion"])
def test_a_body_reference_needs_its_row_as_any_other(kind: str) -> None:
    value = _router()
    prepared = _looped(value.url4)

    assert inline_router_url4(kind, prepared, value.rows) is not None
    assert inline_router_url4(kind, prepared, [{**value.rows[0], "binding": "router_2"}]) is None
    assert inline_router_url4(kind, _looped(value.inline), value.rows) is None


def _with_loop(url4: str, body: str) -> str:
    """``url4`` with one more root source: an ``iterate`` that holds the sources of ``body``."""

    root, inner = build(url4), build(body)
    assert isinstance(root, Expression) and isinstance(inner, Expression)
    loop = iterate("$rows", body=list(inner.sources), intent=text("$router_1_block"))
    return render(expr(*root.sources, src(loop, name="extra"), intent=root.intent))


def test_a_chat_text_with_a_body_reference_needs_the_reference_capability() -> None:
    value = _router()

    assert ROUTER_INPUT_REF in chat_capabilities(_with_loop(value.inline, value.url4))
    assert ROUTER_INPUT_REF not in chat_capabilities(_with_loop(value.inline, value.inline))


@pytest.mark.parametrize("body", ["((", "a, b, ("])
def test_a_body_that_does_not_parse_holds_no_reference(body: str) -> None:
    # WHY no error: the Engine parses a body once per row, and stays the authority on its text.
    loop = Iteration(collection=text("[1]"), body=body, intent="$x")

    assert not holds_reference(Expression(sources=(Source(value=loop, name="loop"),)))


def test_no_decoder_accepts_a_router_in_an_iterate_body() -> None:
    value = _router()
    url4 = _with_loop(value.inline, value.url4)

    with pytest.raises(ValueError):
        _decode_candidate(url4)
    with pytest.raises(ValueError, match=DEFINITION):
        _decode_candidate(url4, router_definitions=value.rows)


def test_a_body_reference_gives_a_fusion_without_router_members_no_row() -> None:
    # WHY the site too: the row names the body's ADMIT exactly, so only the member check refuses it.
    value = _router()
    url4 = _with_loop(plain_fusion(), value.url4)

    refused = refusal(lambda item: _decode_candidate(item, router_definitions=value.rows), url4)

    assert refused == (DEFINITION, "_router_rules")


@pytest.mark.parametrize("kind", ["pipeline", "gate", "model"])
def test_accounting_takes_no_row_for_any_other_root(kind: str) -> None:
    value = _router()

    assert inline_router_url4("router", value.url4, value.rows) == value.inline
    assert inline_router_url4(kind, value.url4, value.rows) is None


def test_a_body_with_no_changed_admit_stays_as_written() -> None:
    loop = Iteration(collection=text("[1]"), body="a:'x',   b:'y'", intent="$a")
    tree = Expression(sources=(Source(value=loop, name="loop"),))

    assert with_admits(tree, lambda _binding, literal: literal) == tree

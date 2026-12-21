"""Open quotes cost linear time end to end, and quoting reads exactly as before.

A run of ``\\'`` pairs holds no quote run that ever closes. Each such ``'`` used to
send a scan to the end of the text again, so 8 000 of them took seconds to parse,
render or inspect. The parity rows below were captured from the scanners before
the linear-time change: the parsed tree or error, the rendering, the remote-call
quote blanking and the carrier kinds must stay exactly what they were, for valid
and malformed quoting alike.

FEATURE: url4 expression parsing and no-I/O carrier inspection.
STORY: as a node operator I parse and inspect expressions I do not control; a
crafted run of unterminated quotes must not stall the node, and well-formed
prose such as ``don't`` must read as it always has.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from url4 import build, render
from url4.core.errors import Url4Error
from url4.core.nodes import (
    Expression,
    Iteration,
    IterationDirectives,
    NamedJob,
    RelExpr,
    RemoteExpr,
    StructObject,
    Text,
    Url,
)
from url4.dag._remote_walk import _unquoted
from url4.dag.execution_carriers import inspect_execution_carriers
from url4.dag.semantics.ensemble import _json_blob_spans

_N = 8_000
# WHY a generous budget: before the change each of these took 7-15 s on a laptop;
# after it, tens of milliseconds. A slow CI runner must never flake the test, and a
# quadratic regression still fails it by an order of magnitude.
_BUDGET_SECONDS = 1.0

_SHAPES = {
    "escaped quotes": "\\'" * _N,
    "escaped quotes as an intent": "a!" + "\\'" * _N,
    "escaped quotes in a group": "(" + "\\'" * _N + ")",
    "groups of escaped quotes": "(\\')" * (_N // 2) + "!x",
    "a uri with groups of escaped quotes": "https://a/" + "(\\')" * (_N // 2),
    "a struct of escaped quotes": "({" + "\\'" * _N + "})!x",
    "apostrophe prose": "a!" + "don't " * _N,
    "odd apostrophe prose": "a!" + "don't " * (_N + 1),
}

_Error = tuple[str, str, int | None, str]


def _outcome(fn: Callable[[str], object], text: str) -> object:
    """The value ``fn`` returns, or its url4 error as (type, code, position, message)."""
    try:
        return fn(text)
    except Url4Error as exc:
        return (type(exc).__name__, f"{exc.code}", getattr(exc, "position", None), str(exc))


def _render(text: str) -> str:
    return render(build(text))


def _kinds(text: str) -> tuple[str, ...]:
    report = inspect_execution_carriers(text)
    return (str(report.root_malformed), *(type(e).__name__ for e in report.entries))


@pytest.mark.parametrize("text", _SHAPES.values(), ids=_SHAPES)
def test_open_quotes_build_render_and_inspect_in_linear_time(text: str) -> None:
    started = time.perf_counter()
    _outcome(build, text)
    _outcome(_render, text)
    _kinds(text)
    _unquoted(text)
    # INVARIANT: no run of open quotes can stall parsing, rendering or inspection.
    assert time.perf_counter() - started < _BUDGET_SECONDS


def test_open_json_strings_are_scanned_in_linear_time() -> None:
    started = time.perf_counter()
    assert _json_blob_spans("{" + '\\"' * _N + "}") == [(0, 2 * _N + 2)]
    assert time.perf_counter() - started < _BUDGET_SECONDS


def test_remote_call_quote_blanking_is_linear_on_its_own() -> None:
    # WHY its own test, on a longer run: before the change the blanking alone took about
    # 0.9 s at 8 000 pairs, inside the shared budget above; three times the run took ~8 s.
    text = "'q' " * _N + "\\'" * (3 * _N)
    started = time.perf_counter()
    # INVARIANT: closed runs are blanked, and the open tail stays exactly as written.
    assert _unquoted(text) == "  " * _N + "\\'" * (3 * _N)
    assert time.perf_counter() - started < _BUDGET_SECONDS


NO_SURFACE: _Error = (
    "RenderError",
    "unrenderable",
    None,
    "an Expression without an intent has no surface form — a parenthesized source group"
    " must carry !intent (or !*intent)",
)

# (expression, parsed, rendered, remote-call quote blanking, carrier kinds), captured
# from the scanners as they were before the linear-time change.
_PARITY_ROWS: list[tuple[str, object, object, str, tuple[str, ...]]] = [
    (
        "a!don't",
        Expression(sources=(Text(value="a"),), intent=Text(value="don't")),
        "('a')!'don\\'t'",
        "a!don't",
        ("False", "InertText"),
    ),
    (
        "a!don't won't",
        Expression(sources=(Text(value="a"),), intent=Text(value="don't won't")),
        "('a')!'don\\'t won\\'t'",
        "a!don t",
        ("False", "InertText"),
    ),
    (
        "(x)!it's 'quoted' text",
        Expression(sources=(Text(value="x"),), intent=Text(value="it's 'quoted' text")),
        "('x')!'it\\'s \\'quoted\\' text'",
        "(x)!it quoted' text",
        ("False", "InertText"),
    ),
    (
        "'it\\'s'",
        Expression(sources=(Text(value="it's"),)),
        NO_SURFACE,
        " ",
        ("False", "InertText"),
    ),
    (
        "'a\\\\'",
        Expression(sources=(Text(value="a\\"),)),
        NO_SURFACE,
        " ",
        ("False", "InertText"),
    ),
    (
        "'unterminated",
        ("ParseError", "malformed_source", 0, 'unterminated quote in "\'unterminated"'),
        ("ParseError", "malformed_source", 0, 'unterminated quote in "\'unterminated"'),
        "'unterminated",
        ("True", "MalformedCarrier"),
    ),
    (
        "\\'\\'\\'",
        Expression(sources=(Text(value="\\'\\'\\'"),)),
        NO_SURFACE,
        "\\'\\'\\'",
        ("False", "InertText"),
    ),
    (
        "a!\\'\\'x",
        Expression(sources=(Text(value="a"),), intent=Text(value="\\'\\'x")),
        "('a')!'\\\\\\'\\\\\\'x'",
        "a!\\'\\'x",
        ("False", "InertText"),
    ),
    (
        "(\\'",
        ("ParseError", "malformed_source", 0, "unclosed '(' in \"(\\\\'\""),
        ("ParseError", "malformed_source", 0, "unclosed '(' in \"(\\\\'\""),
        "(\\'",
        ("True", "MalformedCarrier"),
    ),
    (
        "(\\')!x",
        Expression(sources=(Text(value="\\'"),), intent=NamedJob(value="x")),
        "('\\\\\\'')!x",
        "(\\')!x",
        ("False", "InertText", "StaticCall"),
    ),
    (
        "(\\')(\\')!x",
        ("ParseError", "malformed_source", None, 'unexpected text after group: "(\\\\\')"'),
        ("ParseError", "malformed_source", None, 'unexpected text after group: "(\\\\\')"'),
        "(\\')(\\')!x",
        ("True", "MalformedCarrier"),
    ),
    (
        "https://a/(\\')(\\')",
        Expression(sources=(Url(value="https://a/(\\')(\\')"),)),
        NO_SURFACE,
        "https://a/(\\')(\\')",
        ("False",),
    ),
    (
        "https://a/(b)'c",
        Expression(sources=(Url(value="https://a/(b)'c"),)),
        NO_SURFACE,
        "https://a/(b)'c",
        ("False",),
    ),
    (
        "({k: '\\''})!x",
        Expression(sources=(StructObject(raw="{k: '\\''}"),), intent=NamedJob(value="x")),
        "({k: '\\''})!x",
        "({k:  })!x",
        ("False", "StaticCall"),
    ),
    (
        "({\\'})!x",
        Expression(sources=(StructObject(raw="{\\'}"),), intent=NamedJob(value="x")),
        "({\\'})!x",
        "({\\'})!x",
        ("False", "StaticCall"),
    ),
    (
        "/p(x)!don't",
        Expression(sources=(RelExpr(path="/p", context="x", intent=Text(value="don't")),)),
        NO_SURFACE,
        "/p(x)!don't",
        ("False", "InertText", "StaticCall", "InertText"),
    ),
    (
        "/p?q=('a')!b",
        Expression(sources=(RelExpr(path="/p", context="'a'", intent=NamedJob(value="b")),)),
        NO_SURFACE,
        "/p?q=( )!b",
        ("False", "InertText", "StaticCall"),
    ),
    (
        "url4://n/p(\\')!x",
        Expression(
            sources=(
                RemoteExpr(authority="n", path="/p", context="\\'", intent=NamedJob(value="x")),
            )
        ),
        NO_SURFACE,
        "url4://n/p(\\')!x",
        ("False",),
    ),
    (
        "(a,'b,c')!d",
        Expression(sources=(Text(value="a"), Text(value="b,c")), intent=NamedJob(value="d")),
        "('a', 'b,c')!d",
        "(a, )!d",
        ("False", "InertText", "InertText", "StaticCall"),
    ),
    (
        "(a, b\\', c)!d",
        Expression(
            sources=(Text(value="a"), Text(value="b\\'"), Text(value="c")),
            intent=NamedJob(value="d"),
        ),
        "('a', 'b\\\\\\'', 'c')!d",
        "(a, b\\', c)!d",
        ("False", "InertText", "InertText", "InertText", "StaticCall"),
    ),
    (
        "a!'x' and 'y",
        (
            "ParseError",
            "malformed_source",
            3,
            "unexpected text after quoted value in \"'x' and 'y\"",
        ),
        (
            "ParseError",
            "malformed_source",
            3,
            "unexpected text after quoted value in \"'x' and 'y\"",
        ),
        "a!  and 'y",
        ("True", "MalformedCarrier"),
    ),
    (
        "(a)!'x\\'",
        ("ParseError", "malformed_source", 0, "unterminated quote in \"'x\\\\'\""),
        ("ParseError", "malformed_source", 0, "unterminated quote in \"'x\\\\'\""),
        "(a)!'x\\'",
        ("True", "MalformedCarrier"),
    ),
    (
        "x;k='v\\'",
        (
            "ParseError",
            "malformed_source",
            None,
            "invalid execution-annotation value \"'v\\\\'\" for 'k' (spec §4.2)",
        ),
        (
            "ParseError",
            "malformed_source",
            None,
            "invalid execution-annotation value \"'v\\\\'\" for 'k' (spec §4.2)",
        ),
        "x;k='v\\'",
        ("True", "MalformedCarrier"),
    ),
    (
        "/p('it''s')!q",
        Expression(sources=(RelExpr(path="/p", context="'it''s'", intent=NamedJob(value="q")),)),
        NO_SURFACE,
        "/p(  )!q",
        ("False", "InertText", "StaticCall"),
    ),
    (
        "/f(url4://n/p ' url4://m/q)!x",
        Expression(
            sources=(
                RelExpr(path="/f", context="url4://n/p ' url4://m/q", intent=NamedJob(value="x")),
            )
        ),
        NO_SURFACE,
        "/f(url4://n/p ' url4://m/q)!x",
        ("False", "InertText", "StaticCall"),
    ),
    (
        "/f('url4://n/p')!x",
        Expression(
            sources=(RelExpr(path="/f", context="'url4://n/p'", intent=NamedJob(value="x")),)
        ),
        NO_SURFACE,
        "/f( )!x",
        ("False", "InertText", "StaticCall"),
    ),
    (
        "(\\'\\')*(a)!b",
        Iteration(
            collection=Expression(sources=(Text(value="\\'\\'"),)),
            body="a",
            intent="b",
            directives=IterationDirectives(on_error="collect"),
        ),
        "('\\\\\\'\\\\\\'')*(a)!b",
        "(\\'\\')*(a)!b",
        ("False", "InertText", "InertText", "StaticCall"),
    ),
]


@pytest.mark.parametrize(
    ("text", "parsed", "rendered", "unquoted", "kinds"),
    _PARITY_ROWS,
    ids=range(len(_PARITY_ROWS)),
)
def test_quoting_reads_exactly_as_before(
    text: str, parsed: object, rendered: object, unquoted: str, kinds: tuple[str, ...]
) -> None:
    assert _outcome(build, text) == parsed
    assert _outcome(_render, text) == rendered
    assert _unquoted(text) == unquoted
    assert _kinds(text) == kinds

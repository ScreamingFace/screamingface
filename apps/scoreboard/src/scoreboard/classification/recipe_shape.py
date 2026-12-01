"""Is a stored run one model, or anything more? Counted from the run's own url4 program.

FEATURE: the HubSpot sync's SOTA rule (Filip and Irina, 2026-11-26): a run that calls one model
once is solo; a run with more model calls, one model sampled and combined included ("self
fusion"), is a fusion.

WHY the calls and not the `_sf_recipe` note or `metadata.candidate_kind`: both are labels the
Client attaches, and nothing ties them to what the run executes (Dmitry, #2074 review). The url4
is the program itself. Counting its model calls needs only the url4 grammar: no Client decoder,
no label to trust. Checked on prod 2026-12-01: same SOTA outcome for all 19 submitters as the
note; the 6 runs that differ make exactly one model call.

Parsed with the url4 grammar, never searched as text.
"""

from __future__ import annotations

import logging
from typing import Literal
from urllib.parse import urlsplit

from url4 import (
    Expression,
    Iteration,
    RelExpr,
    RelUrl,
    RemoteExpr,
    Source,
    Text,
    Url,
    Url4Error,
    build,
    walk,
)

CANDIDATE_SOURCE = "candidate"
RECIPE_NOTE_SOURCE = "_sf_recipe"
# WHY these two namespaces: a run's other calls are ScreamingFace operators (`/ensemble/...`:
# combine, select, branch) and grading (`/benchmarks/...`); every other route is a model behind
# the gateway (`/openrouter/...`, endpoint routes). On prod, 2026-12-01, these were the only
# three first path segments across 655 runs.
NON_MODEL_NAMESPACES = frozenset({"ensemble", "benchmarks"})
# WHY a bound: a nested program is opened at most this deep; the Client nests two levels at most.
MAX_DEPTH = 6
EMPTY_INTENT = "''"

type RecipeShape = Literal["solo", "fusion"]

logger = logging.getLogger("scoreboard.recipe_shape")


def _expression(value: str) -> Expression | None:
    try:
        node = build(value)
    except (Url4Error, ValueError, RecursionError):
        return None
    except Exception:  # noqa: BLE001 - fail closed, never crash the sync run
        # WHY: a stored url4 is user input; any other parser failure makes the run unreadable,
        # which withholds the flag on its board, instead of failing the whole CronJob run.
        logger.warning("recipe shape: url4 parser raised unexpectedly", exc_info=True)
        return None
    return node if isinstance(node, Expression) else None


def _program(value: str) -> Expression | None:
    """`value` parsed as a url4 program: an expression that makes at least one call.

    WHY "makes a call": the grammar also reads plain prose (a prompt) as a one-item expression;
    only an expression with a call or a row body in it is a program.
    """
    node = _expression(value)
    if node is None:
        return None
    makes_calls = any(isinstance(inner, (RelExpr, RelUrl, Iteration)) for inner in walk(node))
    return node if makes_calls else None


def _nested(node: object) -> Expression | None:
    """A program written inside `node`: a branch or row body, or quoted text that is a program.

    WHY any quoted text: the Client writes sub-programs into a source's text (a Candidate), and
    into an operator call's instruction (a corrective loop's member and coach calls). A prompt or
    other data text does not parse as a url4 program and is skipped.
    """
    if isinstance(node, Iteration):
        # WHY wrapped as a group: url4 parses an iteration body the same way per row.
        return _program(f"({node.body})!{node.intent or EMPTY_INTENT}")
    if isinstance(node, Text):
        return _program(node.value)
    return None


def _recipe_notes(program: Expression) -> set[int]:
    """The ids of texts that are never a program: the `_sf_recipe` note, and every model call's
    prompt.

    WHY prompts: a prompt that is one path-shaped token, such as Qwen's `/no_think`, parses as a
    bare route and would count as a second model call (second Opus review of #2074). Only an
    operator's instruction (`/ensemble/...`) or a source's text carries a sub-program.
    """
    notes = {
        id(node.value)
        for node in walk(program)
        if isinstance(node, Source) and node.name == RECIPE_NOTE_SOURCE
    }
    prompts = {
        id(node.intent)
        for node in walk(program)
        if isinstance(node, RelExpr) and _is_model_route(node.path)
    }
    return notes | prompts


def _is_model_route(path: str) -> bool:
    segments = [segment for segment in path.split("/") if segment]
    return bool(segments) and segments[0] not in NON_MODEL_NAMESPACES


def _call_path(node: object) -> str | None:
    """The route path `node` calls, or None if it is not a call.

    WHY both forms: `route(input)!'prompt'` parses as a RelExpr, a bare `route?q=...` as a RelUrl
    (Opus review of #2074); both call the route.
    """
    if isinstance(node, RelExpr):
        return node.path
    if isinstance(node, RelUrl):
        return urlsplit(node.value).path
    return None


def _calls_at(node: object, notes: set[int], depth: int) -> int | None:
    """Model calls made at `node` itself, or inside a program written in it; None if unplaceable."""
    if isinstance(node, (Url, RemoteExpr)):
        # WHY fail closed: an absolute URL or a remote url4 node could be a model or not.
        return None
    path = _call_path(node)
    if path is not None:
        return int(_is_model_route(path))
    inner = None if id(node) in notes else _nested(node)
    return 0 if inner is None else _model_calls(inner, depth + 1)


def _model_calls(program: Expression, depth: int = 0) -> int | None:
    """Model calls in `program` and every program nested in it.

    None past the depth bound, or when the program calls a route this cannot place.
    """
    if depth > MAX_DEPTH:
        return None
    notes = _recipe_notes(program)
    calls = 0
    for node in walk(program):
        found = _calls_at(node, notes, depth)
        if found is None:
            return None
        calls += found
    return calls


def recipe_shape(url4_expression: str | None) -> RecipeShape | None:
    """`solo` for one model call, `fusion` for more, None when the run cannot be read.

    INVARIANT: None (neither) for no expression, an unparsable one, no `candidate`, no model
    call at all, or nesting past the bound. The SOTA rule then neither flags the run nor counts
    it as a solo reference.
    """
    if not url4_expression:
        return None
    root = _expression(url4_expression)
    candidate = None
    if root is not None:
        for source in root.sources:
            if isinstance(source, Source) and source.name == CANDIDATE_SOURCE:
                candidate = _nested(source.value)
    calls = _model_calls(candidate) if candidate is not None else None
    if not calls:
        return None
    return "solo" if calls == 1 else "fusion"

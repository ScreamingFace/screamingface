"""Is a stored run one model, or anything more? Counted from the run's own url4 program.

FEATURE: the HubSpot sync's SOTA rule (OME-1991, decided 2026-11-26): a run that calls one model
once is solo; a run with more model calls, one model sampled and combined included ("self
fusion"), is a fusion.

WHY the calls and not the `_sf_recipe` note or `metadata.candidate_kind`: both are labels the
Client attaches, and nothing ties them to what the run executes (#2074 review). The url4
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
    Binding,
    Expression,
    Iteration,
    RelExpr,
    RelUrl,
    RemoteExpr,
    Source,
    Text,
    Url,
    Url4Error,
    VarRef,
    build,
    walk,
)

CANDIDATE_SOURCE = "candidate"
OPERATOR_NAMESPACE = "ensemble"
# WHY these two namespaces: a run's other calls are ScreamingFace operators (`/ensemble/...`:
# combine, select, branch) and grading (`/benchmarks/...`); every other route is a model behind
# the gateway (`/openrouter/...`, endpoint routes). On prod, 2026-12-01, these were the only
# three first path segments across 655 runs.
NON_MODEL_NAMESPACES = frozenset({"ensemble", "benchmarks"})
# WHY `blob`: url4 lowers `/blob/sha256/<hex>` and `url4://<node>/blob/sha256/<hex>` to a file
# fetch, not a call (`packages/url4/src/url4/dag/_lowering.py`, C1 and C2); a recipe that hands a
# model one file is still one model call (#2074 review, 2026-12-02).
FILE_NAMESPACE = "blob"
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
    except Exception as error:  # noqa: BLE001 - fail closed, never crash the sync run
        # WHY: a stored url4 is user input; any other parser failure makes the run unreadable,
        # which withholds the flag on its board, instead of failing the whole CronJob run.
        # WHY the type only: a traceback could quote the stored url4, a researcher's prompt.
        logger.warning("recipe shape: url4 parser raised %s", type(error).__name__)
        return None
    return node if isinstance(node, Expression) else None


def _single_call(node: Expression) -> bool:
    """`route(input)!'prompt'` on its own: url4 reads it as an intent-less one-source expression."""
    if len(node.sources) != 1:
        return False
    only = node.sources[0]
    return isinstance(only.value if isinstance(only, Source) else only, RelExpr)


def _program(value: str) -> Expression | None:
    """`value` parsed as a url4 program, or None.

    A program is a group with an intent, `(...)!'...'`, or one call, `route(input)!'prompt'`,
    and it makes at least one call. WHY: url4 also reads prose, a reference such as `$input`,
    and a lone path such as Qwen's `/no_think` as an intent-less one-source expression; none
    of those is a program (second and third reviews of #2074).
    """
    node = _expression(value)
    if node is None or (node.intent is None and not _single_call(node)):
        return None
    makes_calls = any(isinstance(inner, (RelExpr, RelUrl, Iteration)) for inner in walk(node))
    return node if makes_calls else None


def _is_model_route(path: str) -> bool:
    segments = [segment for segment in path.split("/") if segment]
    return bool(segments) and segments[0] not in NON_MODEL_NAMESPACES


def _is_operator(node: RelExpr) -> bool:
    segments = [segment for segment in node.path.split("/") if segment]
    return bool(segments) and segments[0] == OPERATOR_NAMESPACE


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


def _operator_instructions(program: Expression) -> set[int]:
    """The ids of the texts that may hold a sub-program: the instructions of operator calls.

    WHY only these: the Client writes sub-programs into an operator's instruction (a corrective
    loop's member and coach calls). A model call's prompt, the `_sf_recipe` note and any data
    text are never opened: a prompt or a value that is one path, such as `/no_think`, parses as
    a bare route and would count as a model call (second and third reviews of #2074).
    """
    return {
        id(node.intent)
        for node in walk(program)
        if isinstance(node, RelExpr) and _is_operator(node)
    }


def _operator_outputs(program: Expression) -> set[str]:
    """The names bound to operator calls: a gate's open branch, a corrective loop's next round."""
    return {
        node.name
        for node in walk(program)
        if isinstance(node, Source)
        and node.name
        and isinstance(node.value, RelExpr)
        and _is_operator(node.value)
    }


def _body_calls(node: Iteration, depth: int, operators: set[str]) -> int | None:
    # WHY only over an operator's output: a gate or a loop yields at most one row, so the body's
    # calls are counted once. Over any other collection the body runs once per row, and three
    # rows of one model would read as solo (fourth review of #2074): fail closed.
    collection = node.collection
    if not (isinstance(collection, VarRef) and collection.name in operators):
        return None
    # WHY wrapped as a group: url4 parses a branch or row body the same way per row.
    body = _expression(f"({node.body})!{node.intent or EMPTY_INTENT}")
    # WHY fail closed: a body is always a program; one this parser cannot read hides calls.
    return None if body is None else _model_calls(body, depth + 1)


def _is_file(path: str) -> bool:
    segments = [segment for segment in path.split("/") if segment]
    return bool(segments) and segments[0] == FILE_NAMESPACE


def _route_calls(node: RelExpr | RelUrl, path: str, depth: int) -> int | None:
    calls = int(_is_model_route(path) and not _is_file(path))
    # WHY the input too, read as code: url4 evaluates a call's input before the call, so every
    # call written there runs, in any form (`route(...)`, `route?q=(...)`, a bare route, or
    # several). Unlike a prompt, an input is never data the model reads as text (#2074 review,
    # 2026-12-02: two nested calls read as one).
    context = node.context if isinstance(node, RelExpr) else None
    # WHY wrapped as a group: an input is a source list, as url4 reads it.
    inner = _expression(f"({context})!{EMPTY_INTENT}") if context else None
    nested = 0 if inner is None else _model_calls(inner, depth + 1)
    return None if nested is None else calls + nested


def _calls_at(node: object, instructions: set[int], operators: set[str], depth: int) -> int | None:
    """Model calls made at `node` itself, or inside a program written in it; None if unplaceable."""
    found: int | None = 0
    if (
        isinstance(node, Url)
        and urlsplit(node.value).scheme == "url4"
        and _is_file(urlsplit(node.value).path)
    ):
        found = 0  # a file held by a url4 node, fetched, not called
    elif isinstance(node, (Url, RemoteExpr)):
        # WHY fail closed: an absolute URL or a remote url4 node could be a model or not.
        found = None
    elif isinstance(node, Iteration):
        found = _body_calls(node, depth, operators)
    elif isinstance(node, (RelExpr, RelUrl)):
        found = _route_calls(node, _call_path(node) or "", depth)
    elif isinstance(node, Text) and id(node) in instructions:
        inner = _program(node.value)
        found = 0 if inner is None else _model_calls(inner, depth + 1)
    return found


def _model_calls(program: Expression, depth: int = 0) -> int | None:
    """Model calls in `program` and every program nested in it.

    None past the depth bound, or when the program calls a route this cannot place.
    """
    if depth > MAX_DEPTH:
        return None
    instructions = _operator_instructions(program)
    operators = _operator_outputs(program)
    calls = 0
    for node in walk(program):
        found = _calls_at(node, instructions, operators, depth)
        if found is None:
            return None
        calls += found
    return calls


def _candidate(root: Expression) -> Expression | None:
    """The one Candidate program; None if the url4 names `candidate` other than exactly once.

    WHY exactly once: with two, url4 runs the last binding whatever its form, and a guess could
    classify a program that never ran (third review of #2074).
    """
    named = [node for node in root.sources if isinstance(node, (Source, Binding))]
    candidates = [node for node in named if node.name == CANDIDATE_SOURCE]
    if len(candidates) != 1 or not isinstance(candidates[0], Source):
        return None
    value = candidates[0].value
    return _program(value.value) if isinstance(value, Text) else None


def _count(url4_expression: str) -> int | None:
    """The run's model calls, or None when it cannot be read."""
    try:
        root = _expression(url4_expression)
        candidate = None if root is None else _candidate(root)
        return _model_calls(candidate) if candidate is not None else None
    except Exception as error:  # noqa: BLE001 - fail closed, never crash the sync run
        # WHY the whole count, not only the parse: a stored url4 is user input, and the walk can
        # raise too (`urlsplit` on `https://[abc/x`: "Invalid IPv6 URL"). Uncaught, one such
        # score crashed every sync run at the same place (#2074 review, 2026-12-02).
        logger.warning("recipe shape: reading a url4 raised %s", type(error).__name__)
        return None


def recipe_shape(url4_expression: str | None) -> RecipeShape | None:
    """`solo` for one model call, `fusion` for more, None when the run cannot be read.

    INVARIANT: None (neither) for no expression, an unparsable one, no `candidate`, no model
    call at all, or nesting past the bound. The SOTA rule then neither flags the run nor counts
    it as a solo reference.
    """
    calls = _count(url4_expression) if url4_expression else None
    if not calls:
        return None
    return "solo" if calls == 1 else "fusion"


# --- shared readers -------------------------------------------------------------------------
# AIDEV-NOTE: the registry's fingerprints (`scoreboard/registry/fingerprint.py`) walk the same
# program this module counts, so they read it through these, never through a second parser path.


def parse_expression(value: str) -> Expression | None:
    """`value` parsed as a url4 expression, or None when the parser rejects it."""
    return _expression(value)


def parse_program(value: str) -> Expression | None:
    """`value` parsed as a url4 program (see `_program`), or None."""
    return _program(value)


def candidate_program(url4_expression: str) -> Expression | None:
    """The run's one Candidate program, or None when there is not exactly one."""
    root = _expression(url4_expression)
    return None if root is None else _candidate(root)

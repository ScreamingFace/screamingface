"""Whether chat text calls the SyftHub route (spec D17.1; plan PD59).

FEATURE: the token of `connect("syfthub", ...)` goes only on a chat call whose URL4 text calls the
route `/syfthub`. The url4 parser reads the text, never a regex over the whole text, so a prompt
that only names the route is not a call. The walk is the walk of the Engine
(`benchmarks/expression_routes.py`): the static nodes, the iteration templates, the local call
contexts and a text literal that holds a whole expression.

AIDEV-NOTE: this walk is a copy of the Engine walk;
tests/test_source_connection.py::test_dc8_the_route_walk_agrees_with_the_engine_walk fails when the
two differ.

INVARIANT: never raises. Text that does not parse calls nothing, so it gets no header.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

from url4 import Iteration, Node, RelExpr, RelUrl, Text, Url4Error, build, walk
from url4.core.parser import split_top_level_commas

from screamingface.source import PROVIDERS

# The route of the provider `syfthub`, from the one table of providers (PD49).
SYFTHUB_ROUTE: Final = PROVIDERS["syfthub"].route
# WHY an empty intent: `build` needs a complete expression around a source list.
_INERT_INTENT: Final = "''"
_LITERAL_PATH: Final = re.compile(r"/[A-Za-z0-9\-_.~]+(?:/[A-Za-z0-9\-_.~]+)*")
_PATH_TAILS: Final = frozenset({"", "(", ")", "?", "#", ";", "!", ","})


def calls_source_route(text: str) -> bool:
    """True when the URL4 text has a call of the route `/syfthub` at any depth."""
    if not text.lstrip().startswith("("):
        return False  # WHY: the chat rule of the Engine; other text is a gateway model id.
    try:
        return _calls_route(build(text))
    except (Url4Error, RecursionError):
        return False


def _calls_route(root: Node) -> bool:
    pending = [root]
    while pending:
        for node in walk(pending.pop()):
            if isinstance(node, RelExpr) and _is_route(node.path):
                return True
            if isinstance(node, RelUrl) and _is_route(node.value):
                return True
            pending.extend(_embedded(node))
    return False


def _is_route(reference: str) -> bool:
    selected = reference.strip()
    match = _LITERAL_PATH.match(selected)
    return (
        match is not None
        and match.group() == SYFTHUB_ROUTE
        and selected[match.end() :][:1] in _PATH_TAILS
    )


def _embedded(node: Node) -> Iterator[Node]:
    for source in _embedded_texts(node):
        try:
            yield build(source)
        except Url4Error:
            continue  # WHY: one template that does not parse must not hide the others.


def _embedded_texts(node: Node) -> Iterator[str]:
    match node:
        case Iteration(body=body, intent=intent, reducer=reducer):
            if body:
                yield f"({body})!{_INERT_INTENT}"
            yield from (template for template in (intent, reducer) if template)
        case RelExpr(context=context) if context and "@" not in context:
            slots = ",".join(filter(str.strip, split_top_level_commas(context)))
            yield f"({slots})!{_INERT_INTENT}"
        case Text(value=value) if value.lstrip().startswith("("):
            yield value
        case _:
            pass


__all__ = ["SYFTHUB_ROUTE", "calls_source_route"]

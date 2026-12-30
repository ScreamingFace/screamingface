"""Whether the parts of a parsed recipe that url4 reads late can be read.

An iterate body is a text that url4 parses only as it compiles the iteration, so a parsed root can
hold one that does not parse. The context of a call is such a text too: it holds sources of its own,
and an iteration or a group among them. So is an address that answers a group: url4 reads it as the
code of a node only as it compiles the group.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from screamingface_engine.benchmarks.operation_outputs import parsed_iterate_body
from url4.core.descriptor_head import deferrable_group
from url4.core.errors import ParseError
from url4.core.grammar import parse
from url4.core.intent import parse_code_pointer
from url4.core.nodes import Expression, Iteration, Node, RelExpr, RelUrl, walk
from url4.core.parser import build, split_intent, split_top_level_commas

# WHY a limit: each level parses its text again, and the caller may be the event loop.
_LEVELS = 8


def has_unread_part(root: Expression) -> bool:
    """Whether ``root`` holds a body, a call's context or an answering address that url4 refuses.

    INVARIANT: it errs toward True: a text nested deeper than it reads counts as unread.
    """
    return _has_unread(root, _LEVELS)


def _has_unread(node: Node, levels: int) -> bool:
    try:
        later = [text for part in walk(node) for text in _later(part)]
    except RecursionError:
        return True
    return any(text is None or levels == 0 or _has_unread(text, levels - 1) for text in later)


def _later(part: Node) -> Iterator[Node | None]:
    """The trees of the texts that ``part`` keeps; None for one that url4 refuses."""
    match part:
        case Iteration(reducer=str(reducer)) if _refuses(parse, split_intent(reducer)[0]):
            yield None
        case Iteration():
            yield parsed_iterate_body(part)
        case RelExpr(context=str(context)) if "(" in context:
            yield from _sources(context)
        case Expression(intent=RelUrl(value=address)) if _refuses(parse_code_pointer, address):
            yield None
        case _:
            pass


def _refuses(read: Callable[[str], object], text: str) -> bool:
    try:
        read(text)
    except ParseError:
        return True
    return False


def _sources(context: str) -> list[Node | None]:
    """The sources of a call's ``context`` as url4 lowers them; none when it is prose.

    WHY prose: one segment that is no source makes url4 ship the whole context as it is. A group
    url4 defers is a source whatever is in it, so there a broken part is one the run meets.
    """
    try:
        return [_source(text) for part in split_top_level_commas(context) if (text := part.strip())]
    except ParseError:
        return []


def _source(segment: str) -> Node | None:
    group = deferrable_group(segment)
    if group is None:
        return parse(segment)
    try:
        return build(group[2])
    except ParseError:
        return None


__all__ = ["has_unread_part"]

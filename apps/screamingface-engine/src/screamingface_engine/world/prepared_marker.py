"""Whether a root ``q`` asks for a prepared Router input: a bounded lexical read (C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. The root ``GET /?q=``, ``POST /runs``
and a Run's driver read a root in three ways before its prerequisites (`classify_root`): prepared
on a marker, ordinary when no read of ``q`` can find a site, and ambiguous otherwise. One scan
decides an ambiguous root, and only a scan that finds no site makes it ordinary. The marker grants
nothing: the full scan before admission, and the run's own, decide.

A marker is a call site, not a spelling: a path token at a structural position that names the
question route, or the intent of an ADMIT site whose JSON names a prepared definition
(`names_prepared_definition`). The read descends into the intent of an evaluated route only,
the routes whose intent the run's own scan reads as an expression; any other quoted text, a
model's prompt or an inline question, is data, so prose that spells either marker is none.

INVARIANT: no url4 parse, no recursion, and no depth at which a call site stops counting. Each
quoting level is one linear pass with an explicit stack over the intents of the level above, each
unescaped once, so a level holds no more text than its parent; a quote ``k`` levels down costs
``2**(k-1) - 1`` escapes in ``q`` itself, so the read ends after about ``log2(len(q))`` levels and
its work is bounded by ``len(q) * log2(len(q))``. A ``q`` url4 refuses still classifies.
INVARIANT (ordinary is a proof): a ``q`` with no ``$`` interpolates nothing, so every path and
intent the run reads is text of ``q``; url4 quoted text has two escapes that each drop a backslash,
so ``q`` with every backslash removed holds the question route or a claim's text at any depth of
quoting; and a claim's JSON hides that text only behind a ``\\u`` escape.
WHY no url4 import: this module is not on the url4 allowlist (`tests/unit/test_url4_executor.py`);
the two escapes of url4 quoted text are read here as url4's grammar states them.
"""

from __future__ import annotations

import enum
import re
from typing import Final

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import (
    MEMBER_ROUTE as CORRECTIVE_MEMBER_ROUTE,
)
from screamingface_engine.benchmarks.ensemble.policy import ROLE_ROUTE as CORRECTIVE_ROLE_ROUTE
from screamingface_engine.world.router_spec_ref import (
    PREPARED_CLAIM_TEXTS,
    names_prepared_definition,
)
from screamingface_engine.world.router_steps import (
    ROUTER_ADMIT_ROUTE,
    ROUTER_ANSWER_ROUTE,
    ROUTER_QUESTION_ROUTE,
)

EXPRESSION_INTENT_ROUTES: Final = frozenset(
    {CANDIDATE_ROUTE, CORRECTIVE_MEMBER_ROUTE, CORRECTIVE_ROLE_ROUTE, ROUTER_ANSWER_ROUTE}
)
"""The routes whose intent the run's scan reads as an expression (`gateway_endpoints`)."""

# A path token runs to the next delimiter; its query, directives and fragment stay in it.
_TOKEN = re.compile(r"/[^\s(){}\[\],!'*]*")
_ROUTE_END = re.compile(r"[?;#]")
# WHY: where a source may start. After a letter, a digit or `!`, a `/` is inside a longer path,
# a scheme's authority, or a bare intent: no call.
_STRUCTURAL = frozenset("(,{[:= \t\r\n")
# The text a site is read from when nothing interpolates: the question route, a claim's names.
_SITE_TEXTS: Final = (ROUTER_QUESTION_ROUTE, *PREPARED_CLAIM_TEXTS)


class Marking(enum.Enum):
    """What the lexical read of a root ``q`` settles (`classify_root`)."""

    PREPARED = "prepared"
    """A marker: the prepared path, whose scan reads ``q`` before its admission."""
    AMBIGUOUS = "ambiguous"
    """The read cannot settle ``q``: one scan of it decides, and fails closed."""
    ORDINARY = "ordinary"
    """No read of ``q`` can find a site: the ordinary path, with no scan."""


def classify_root(q: str) -> Marking:
    """The marking of ``q``: a marker first, then whether any text a site is read from remains.

    INVARIANT: one bounded pass per quoting level for the marker, then linear substring reads;
    no url4 parse, no recursion and no depth limit, as `prepared_marker`.
    """
    if prepared_marker(q):
        return Marking.PREPARED
    return Marking.AMBIGUOUS if _unsettled(q) else Marking.ORDINARY


def _unsettled(q: str) -> bool:
    """Whether ``q`` holds text a site could be read from (the module's ordinary proof)."""
    if "$" in q or "\\u" in q:
        return True
    plain = q.replace("\\", "")
    return any(text in plain for text in _SITE_TEXTS)


def prepared_marker(q: str) -> bool:
    """Whether ``q`` calls the question route or gives an ADMIT a prepared definition."""

    level = [q]
    # INVARIANT: every level is read, however deep: a prepared site the run's own scan would find
    # is never left to the ordinary path (the bound is the escapes, see the module docstring).
    while level:
        nested: list[str] = []
        if any(_Pass(text, nested).marks() for text in level):
            return True
        level = nested
    return False


class _Pass:
    """One linear pass over one level's text outside its quoted runs; queues evaluated intents.

    INVARIANT: ``_head`` is the route of the call whose context or intent may follow at once: set
    by a path token or by the ``)`` that closes its context, good for one character only; and
    ``_intent_of`` is that route once its ``!`` is read, good for the next character only.
    """

    __slots__ = ("_head", "_i", "_intent_of", "_nested", "_quotes", "_stack", "_text")

    def __init__(self, text: str, nested: list[str]) -> None:
        self._text, self._nested = text, nested
        self._stack: list[str | None] = []
        self._head: str | None = None
        self._intent_of: str | None = None
        self._quotes = True
        self._i = 0

    def marks(self) -> bool:
        while self._i < len(self._text):
            if self._step():
                return True
        return False

    def _step(self) -> bool:
        char, follows, intent = self._text[self._i], self._head, self._intent_of
        self._head = self._intent_of = None
        if char == "'" and self._quotes:
            return self._quoted(intent)
        if char == "/" and (self._i == 0 or self._text[self._i - 1] in _STRUCTURAL):
            return self._path()
        match char:
            case "(":
                self._stack.append(follows)
            case "{":
                self._stack.append(None)
            case ")" | "}":
                self._head = self._stack.pop() if self._stack else None
            case "!":
                self._intent_of = follows
            case _:
                pass
        self._i += 1
        return False

    def _quoted(self, intent: str | None) -> bool:
        end = _run_end(self._text, self._i)
        if end is None:
            # WHY no later run: one that does not close leaves none after it that does (url4
            # reads every later quote as a literal too), and this keeps the pass linear.
            self._quotes = False
            self._i += 1
            return False
        quoted, self._i = self._text[self._i + 1 : end - 1], end
        return _marks(intent, quoted, self._nested)

    def _path(self) -> bool:
        token = _TOKEN.match(self._text, self._i)
        assert token is not None
        route = _ROUTE_END.split(token.group(), maxsplit=1)[0]
        if route == ROUTER_QUESTION_ROUTE or route.startswith(ROUTER_QUESTION_ROUTE + "/"):
            return True
        self._head, self._i = route, token.end()
        return False


def _marks(route: str | None, quoted: str, nested: list[str]) -> bool:
    """Whether the intent ``quoted`` of ``route`` marks the request; queues an evaluated one."""
    if route == ROUTER_ADMIT_ROUTE:
        return names_prepared_definition(_unescaped(quoted))
    if route in EXPRESSION_INTENT_ROUTES:
        nested.append(_unescaped(quoted))
    return False


def _run_end(text: str, start: int) -> int | None:
    """The index just past the quoted run opening at ``start``; None when it never closes."""
    i, n = start + 1, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
        elif text[i] == "'":
            return i + 1
        else:
            i += 1
    return None


def _unescaped(quoted: str) -> str:
    """A run's text with url4's escapes read; any other backslash keeps the next character."""
    return re.sub(r"\\(.)", r"\1", quoted, flags=re.DOTALL)


__all__ = ["EXPRESSION_INTENT_ROUTES", "Marking", "classify_root", "prepared_marker"]

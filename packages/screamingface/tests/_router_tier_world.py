"""The offline world of a compiled sf.Cascade: a tier's vote, and calls that fail.

WHY its own stand-ins: a Gate over a tier reads the vote of the tier, so the vote must say whether
any member gave a text. A blank text is no vote (``no_votes``), as the published combine contract
says, and an absent member is a row that is not there.
INVARIANT: a failing route raises. url4 then keeps the slot out only when the slot is optional, so
a test with a failing classifier sees whether the compiled slot has that mark.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence

from _router_stage_world import World
from url4.io.static import RouteHandler

_MEMBER = "/ensemble/router/v1/member"
_COMBINE = "/ensemble/combine/v1"
_JOIN = "/ensemble/branch/v1/join"


class RouteDownError(RuntimeError):
    """The error of a route that a test takes down."""


class TierWorld(World):
    """``World`` with the vote of a tier; each route in ``down`` fails when it is called.

    WHY counts name the bindings: a tier runs only after the vote of the tier before it, so the
    votes run in the order of their numbers, and the read of a Router follows its own join.
    """

    def __init__(self, replies: Mapping[str, str], *, down: Sequence[str] = ()) -> None:
        super().__init__({**replies, **dict.fromkeys(down, ""), _MEMBER: ""})
        self._down = frozenset(down)
        self._votes: dict[str, str] = {}
        self._selected = False

    def _logged(self, name: str, step: Callable[[str, str], str]) -> RouteHandler:
        own = {_MEMBER: self._member, _COMBINE: self._vote, _JOIN: self._joined}
        return super()._logged(name, self._fails if name in self._down else own.get(name, step))

    def _fails(self, _context: str, _intent: str) -> str:
        raise RouteDownError("the route is down")

    def _router_join(self, context: str, _intent: str) -> str:
        self._selected = json.loads(json.loads(context)["decision"])["slot"] is not None
        return super()._router_join(context, _intent)

    def _member(self, context: str, _intent: str) -> str:
        """The answer of a Router as the list its slot expands: no element after an abstention."""

        return json.dumps([context] if self._selected else [])

    def _vote(self, context: str, _intent: str) -> str:
        """The first text with the most holders."""

        rows = json.loads(json.loads(context)["panel"])
        texts = [row["result"] for row in rows if (row.get("result") or "").strip()]
        binding = f"synthesis_{len(self._votes) + 1}"
        self._votes[binding] = max(texts, key=Counter(texts).__getitem__, default="")
        self._answered[binding] = bool(texts)
        return self._votes[binding]

    def _branch_decide(self, _context: str, intent: str) -> str:
        """``answered`` over a vote. A Gate escalates when it is false; it never abstains there."""

        spec = json.loads(intent)
        branch = "then" if self._answered[spec["panel"]["binding"]] else "otherwise"
        record = {"branch": branch, "not_run": [], "terminal": spec["terminal"]}
        self.gates.append(record)
        return json.dumps(record)

    def _joined(self, context: str, intent: str) -> str:
        """The body of the chosen branch, the vote when the branch is that step, or its word."""

        value, spec = json.loads(context), json.loads(intent)
        branch = json.loads(value["decision"])["branch"]
        if branch in value:
            (text,) = json.loads(value[branch])
            return text
        step = spec[branch] == "step"
        return self._votes[spec["panel"]["binding"]] if step else f"<{spec[branch]}>"

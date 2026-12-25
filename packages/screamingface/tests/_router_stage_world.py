"""An offline world for a compiled Candidate: url4 runs it, and small stand-ins answer its steps.

WHY stand-ins: the steps belong to the Engine. Each one here follows the published step contract
(a Router's admit, open, decide and join; a Gate's after, open, decide and join; keywords; concat)
and nothing else, so a test sees which calls a compiled text makes and what each call reads.
INVARIANT: every call is written down before it is answered; "no call" is read from that list.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from _router_stage_fixtures import compile_stage
from url4.core.context import Context
from url4.dag import ExecutionContext, run
from url4.io.static import RouteHandler, StaticIOLayer

import screamingface as sf

QUESTION = "Q asks for code"
_ROUTER = "/ensemble/router/v1/"
_BRANCH = "/ensemble/branch/v1/"
KEYWORDS = "/ensemble/select/v1/keywords"
_COMBINE = "/ensemble/combine/v1"
SOURCE = "/syfthub"


class World:
    """One Case: ``replies`` maps a Model or source route to its answer."""

    def __init__(self, replies: Mapping[str, str]) -> None:
        self.calls: list[tuple[str, str]] = []
        self.gates: list[dict[str, Any]] = []
        self._answered: dict[str, bool] = {}
        self._routes = dict(replies)

    def reads(self, route: str) -> list[str]:
        """The context of each call of ``route``, in call order."""

        return [context for name, context in self.calls if name == route]

    def called(self) -> list[str]:
        """The Model and source routes called, sorted: url4 runs independent calls at once."""

        return sorted(name for name, _ in self.calls if not name.startswith("/ensemble/"))

    async def answer(self, recipe: sf.Recipe) -> str:
        steps: dict[str, Callable[[str, str], str]] = {
            f"{_ROUTER}admit": _admit,
            f"{_ROUTER}open": _router_open,
            f"{_ROUTER}decide": _router_decide,
            f"{_ROUTER}join": self._router_join,
            f"{_BRANCH}after": lambda _context, _intent: "",
            f"{_BRANCH}open": _branch_open,
            f"{_BRANCH}decide": self._branch_decide,
            f"{_BRANCH}join": _branch_join,
            KEYWORDS: _keywords,
            _COMBINE: _concat,
        }
        replies = {name: _replying(text) for name, text in self._routes.items()}
        routes = {name: self._logged(name, step) for name, step in (steps | replies).items()}
        context = ExecutionContext(
            io=StaticIOLayer(routes=routes), scope=Context(bindings={"input": QUESTION})
        )
        return await run(compile_stage(recipe).url4, ctx=context)

    def _logged(self, name: str, step: Callable[[str, str], str]) -> RouteHandler:
        def handler(context: str, intent: str) -> str:
            self.calls.append((name, context))
            return step(context, intent)

        return handler

    def _router_join(self, context: str, _intent: str) -> str:
        value = json.loads(context)
        slot = json.loads(value["decision"])["slot"]
        self._answered[json.loads(value["admit"])["router"]] = slot is not None
        return "" if slot is None else _only(value[slot])

    def _branch_decide(self, context: str, intent: str) -> str:
        """The branch of one Gate; a panel that did not answer opens none (the abstain rule)."""

        spec = json.loads(intent)
        when = spec["when"]
        # A Gate refuses a context with no input summary, whatever its selectors are.
        keywords = json.loads(json.loads(context)["keywords"]) if spec["selectors"] else {}
        if spec["selectors"]:
            assert "summary" in keywords
        labels = _labels(spec, keywords, json.loads(context).get("selectors", {}))
        branch: str | None
        if when["observe"] == "answered":
            branch = "then" if self._answered[spec["panel"]["binding"]] else None
        else:
            seen = labels[when["observe"].removeprefix("label:")]
            branch = "then" if seen == when["value"] else "otherwise"
        run_none = branch == "otherwise" and spec["otherwise"] == "skip"
        record = {
            "branch": None if run_none else branch,
            "not_run": sorted(set(spec["selectors"]) - set(labels)),
            "terminal": spec["terminal"],
        }
        self.gates.append(record)
        return json.dumps(record)


def _replying(text: str) -> Callable[[str, str], str]:
    return lambda _context, _intent: text


def _only(rows: str) -> str:
    (text,) = json.loads(rows)
    assert isinstance(text, str)
    return text


def _admit(context: str, intent: str) -> str:
    envelope = json.loads(intent)
    labels = [row["label"] for row in envelope["definition"]["candidates"]]
    question = json.loads(context)["input"]
    return json.dumps({"router": envelope["router"], "input": question, "labels": labels})


def _router_open(context: str, intent: str) -> str:
    return "[{}]" if intent == "classify" or json.loads(context)["slot"] == intent else "[]"


def _router_decide(context: str, _intent: str) -> str:
    """The one candidate whose label the classifier gave; any other text selects none."""

    value = json.loads(context)
    labels = json.loads(value["admit"])["labels"]
    reply = _only(value["evidence"])
    return json.dumps({"slot": f"c{labels.index(reply)}" if reply in labels else None})


def _branch_open(context: str, intent: str) -> str:
    return "[{}]" if json.loads(context)["branch"] == intent else "[]"


def _branch_join(context: str, _intent: str) -> str:
    value = json.loads(context)
    branch = json.loads(value["decision"])["branch"]
    return "" if branch is None else _only(value[branch])


def _keywords(context: str, intent: str) -> str:
    result: dict[str, Any] = {"summary": {"chars": len(context)}}
    for name, spec in json.loads(intent).items():
        found = [row["label"] for row in spec["rules"] if re.search(row["pattern"], context)]
        result[name] = found[:1]
    return json.dumps(result)


def _labels(
    spec: dict[str, Any], keywords: dict[str, Any], replies: dict[str, str]
) -> dict[str, str | None]:
    """The label each selector of the spec gave; a selector with no result is left out."""

    found: dict[str, str | None] = {}
    for name, selector in spec["selectors"].items():
        if selector["kind"] == "keywords":
            found[name] = next(iter(keywords[name]), None)
        elif name in replies:
            found[name] = replies[name]
    return found


def _concat(context: str, _intent: str) -> str:
    rows = json.loads(json.loads(context)["panel"])
    return "\n".join(row["result"] for row in rows if row["result"])

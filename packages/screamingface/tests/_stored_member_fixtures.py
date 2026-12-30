"""A stored root sf.Fusion whose sf.Router members hold prepared definitions (C2, C15 rule 4b).

FEATURE: prepared-in-Fusion read-back. Authoring refuses a prepared member, so each stored url4 is
an inline compile whose chosen ADMIT literals are replaced in the text.
WHY the text and the contract encoders of the root tests: the expected bytes then come from C2 and
C3 as written, never from the reader, the walker or the carrier encoder under test.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from typing import Any, NamedTuple

import test_router_accounting_prepared_reference_refusals as root
from _router_member_fixtures import (
    SIBLING,
    compiled,
    fusion,
    gate_pipeline,
    llm_router,
    regex_router,
    router_first,
    router_last,
    scoring_router,
    two_routers,
)

import screamingface as sf

type Row = dict[str, Any]


class Stored(NamedTuple):
    """The inline compile, the same Candidate with its prepared members, and their rows."""

    inline: str
    url4: str
    rows: list[Row]


def admit_text(url4: str, join: str) -> str:
    """The quoted ADMIT literal of the Router ``join``."""

    start = url4.index(f"{join}_admit:")
    begin = url4.index("!'", start) + 2
    return url4[begin : url4.index("'", begin)]


def with_admit(url4: str, join: str, literal: str) -> str:
    """``url4`` with the one ADMIT literal of ``join`` replaced, and every other byte kept."""

    old = f"!'{admit_text(url4, join)}'"
    assert url4.count(old) == 1 and "'" not in literal
    return url4.replace(old, f"!'{literal}'")


def reference_text(url4: str, join: str) -> str:
    """C2's reference carrier to the inline definition of ``join``."""

    return root._carrier(root._reference(json.loads(admit_text(url4, join))))


def row_of(url4: str, join: str) -> Row:
    return root._row(json.loads(admit_text(url4, join))["definition"], join)


def stored(inline: str, joins: Collection[str]) -> Stored:
    """``inline`` with the ADMIT of each of ``joins`` prepared, and the rows sorted as strings."""

    url4 = inline
    for join in joins:
        url4 = with_admit(url4, join, reference_text(inline, join))
    return Stored(inline, url4, [row_of(inline, join) for join in sorted(joins)])


def _same_definition() -> sf.Recipe:
    """Two Routers with one ``D``: only the binding tells their references and rows apart."""

    def router(name: str) -> sf.Router:
        return sf.Router(
            classifier=sf.RegexClassifier([("code", "code")]),
            policy=sf.RoutingPolicy(match="exact"),
            select="one",
            candidates={"code": {"model": "acme/code"}},
            name=name,
        )

    return fusion([router("one"), router("two")])


def _with_iterates() -> sf.Recipe:
    """A Gate sibling and a Gate writer: both compile to ``iterate`` bodies beside the Routers."""

    return fusion(
        [llm_router("first"), gate_pipeline(), scoring_router("second")], writer=gate_pipeline()
    )


def _eleven() -> sf.Recipe:
    return fusion([regex_router(f"r{number}") for number in range(1, 12)])


type Case = tuple[Callable[[], sf.Recipe], tuple[str, ...]]

CASES: dict[str, Case] = {
    "one-beside-a-model": (router_first, ("router_1",)),
    "a-model-first": (router_last, ("router_1",)),
    "both": (two_routers, ("router_1", "router_2")),
    "prepared-then-inline": (two_routers, ("router_1",)),
    "inline-then-prepared": (two_routers, ("router_2",)),
    "quorum": (lambda: two_routers(1), ("router_1", "router_2")),
    "one-definition-twice": (_same_definition, ("router_1", "router_2")),
    "beside-iterate-bodies": (_with_iterates, ("router_1", "router_2")),
    "eleven": (_eleven, tuple(f"router_{number}" for number in range(1, 12))),
    "ten-of-eleven": (_eleven, tuple(f"router_{number}" for number in range(2, 12))),
}


def stored_case(name: str) -> Stored:
    build, joins = CASES[name]
    return stored(compiled(build()), joins)


def plain_fusion() -> str:
    return compiled(fusion([SIBLING, "acme/other"]))

"""Hand-built URL4 starts that hold many Router ADMIT sites (C9, C16), with no SDK in between."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from router_ref_support import reference, transport
from router_support import choice_definition, envelope, fixed_definition

from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE
from url4.wire.subrequest import quote_prompt as quote

type Site = tuple[str, str]
"""One ADMIT site: its binding and its literal intent."""


def inline(binding: str, definition: dict[str, Any] | None = None) -> Site:
    document = envelope(definition or fixed_definition(), router=binding)
    return binding, json.dumps(document, separators=(",", ":"))


def prepared(binding: str, definition: dict[str, Any] | None = None) -> Site:
    return binding, transport(reference(definition or fixed_definition(), router=binding))


def names(count: int) -> list[str]:
    return [f"router_{n}" for n in range(1, count + 1)]


def admit(binding: str, intent: str) -> str:
    """One ADMIT call over the start's question, with ``intent`` as URL4 text."""
    return f"{ROUTER_ADMIT_ROUTE}?binding={binding}&q=({{input: '$question'}})!{intent}"


def start(sites: Sequence[Site], *more: str) -> str:
    """One start with each site at its own carrier position, then the sources ``more``."""
    parts = ["question:0.0:'Which integral is this'"]
    parts += [
        f"site_{index}:0.0:{admit(binding, quote(intent))}"
        for index, (binding, intent) in enumerate(sites)
    ]
    return "(" + ", ".join([*parts, *more]) + ")!'$question'"


REPEATED = {
    "inline": start([inline("router_1"), inline("router_1")]),
    "prepared": start([prepared("router_1"), prepared("router_1")]),
    "inline then prepared": start([inline("router_1"), prepared("router_1")]),
    "two definitions": start([prepared("router_1"), prepared("router_1", choice_definition())]),
    "not adjacent": start([prepared("router_1"), prepared("router_2"), prepared("router_1")]),
}
"""Starts that declare one binding at two carrier positions."""

OVER = {
    "257 inline": start([inline(name) for name in names(257)]),
    "257 prepared": start([prepared(name) for name in names(257)]),
}
"""Starts with one Router site too many."""

LIMITED = {**REPEATED, **OVER}

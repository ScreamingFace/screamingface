"""Recipes whose sf.Fanout block a sf.Router writes: ``sf.Synthesize(router)`` (C15 2f to 6d, C18).

FEATURE: Router placement, the Fusion synthesizer. ``WRITES`` holds valid Candidates, each with the
name and the models it must have. ``block`` is F2.1 of the test plan and ``combined`` is F8.5.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from _router_member_fixtures import (
    fusion,
    gate_pipeline,
    llm_router,
    regex_router,
    scoring_router,
    subset_router,
)
from _router_stage_fixtures import Case, _models, compile_stage, default_subset_router, vote_router

import screamingface as sf

A, B = "acme/a", "acme/b"
PAIR: tuple[str, str] = (A, B)


def block(
    router: sf.Router,
    members: Sequence[str | sf.Recipe] = PAIR,
    quorum: int | Literal["all"] = "all",
) -> sf.Recipe:
    return fusion(members, writer=router, quorum=quorum)


def combined(router: sf.Router) -> sf.Recipe:
    """F8.5: after a narrow step the writer is the last stage of the lowered Pipeline."""

    return sf.Fanout(PAIR) >> sf.Concat() >> sf.Synthesize(router)


_ONE = _models("first", tail=())

# INVARIANT: the names and models are written by hand from the contract, never read from a compile.
WRITES: dict[str, Case] = {
    "llm": Case(lambda: block(llm_router()), "a+b", (*PAIR, *_ONE)),
    "one-member": Case(lambda: block(llm_router(), [A]), "a", (A, *_ONE)),
    "default": Case(
        lambda: block(llm_router(default="first/default")), "a+b", (*PAIR, *_ONE, "first/default")
    ),
    "regex": Case(lambda: block(regex_router()), "a+b", (*PAIR, *_ONE)),
    "scoring": Case(lambda: block(scoring_router()), "a+b", (*PAIR, *_ONE)),
    "subset": Case(lambda: block(subset_router()), "a+b", (*PAIR, *_ONE, "first/synthesis")),
    "default-subset": Case(
        lambda: block(default_subset_router()),
        "a+b",
        (*PAIR, *_ONE, "first/default", "first/synthesis"),
    ),
    "vote": Case(lambda: block(vote_router()), "a+b", (*PAIR, *_ONE)),
    "quorum": Case(lambda: block(llm_router(), quorum=1), "a+b", (*PAIR, *_ONE)),
    "optional-member": Case(
        lambda: block(llm_router(), [A, sf.Model(B, optional=True)]), "a+b", (*PAIR, *_ONE)
    ),
    "chain-member": Case(
        lambda: block(llm_router(), [A, sf.Pipeline(["acme/c", B])]),
        "a+c->b",
        (A, "acme/c", B, *_ONE),
    ),
    "block-member": Case(
        lambda: block(llm_router(), [A, fusion([B, "acme/c"])]),
        "a+b+c",
        (A, B, "acme/c", "acme/writer", *_ONE),
    ),
    "gate-member": Case(
        lambda: block(llm_router(), [A, gate_pipeline()]),
        "a+draft->gate",
        (A, "gate/draft", "gate/code", "gate/math", "gate/selector", *_ONE),
    ),
}


def writer_url4(name: str) -> str:
    return compile_stage(WRITES[name].build()).url4

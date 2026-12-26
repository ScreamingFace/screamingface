"""URL4 starts whose Router, or C19 mark, is in a recipe that url4's scan leaves unread, and the
blocks that run more than one selected Model (C4, C12)."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote as percent

from router_admission_starts import (
    BLOCK,
    CALLED,
    MARK,
    MARKED_FUSION,
    OPEN,
    ORDINARY,
    PROTOCOL,
    ROOT,
    RUNTIME_PROTOCOL,
    TWO_MODELS,
    asked,
    instead,
    within,
)
from router_block_support import block
from router_support import llm_definition
from routing_support import MODELS

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.definition import link_candidate
from screamingface_engine.benchmarks.ensemble.policy import MEMBER_ROUTE as CORRECTIVE_MEMBER_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import ROLE_ROUTE as CORRECTIVE_ROLE_ROUTE
from url4.wire.subrequest import quote_prompt as quote

_CONTRACTS = Path(__file__).parent / "data" / "combine_contract"
_EVALUATORS = {
    "Candidate": CANDIDATE_ROUTE,
    "corrective member": CORRECTIVE_MEMBER_ROUTE,
    "corrective role": CORRECTIVE_ROLE_ROUTE,
}
_NODE_ROUTES = ("/v1", "/v1/any")
"""The two forms of the address at which a node evaluates an expression."""
_COMPLETED_MARK = MARKED_FUSION.replace(f";{MARK}", "$p")
_PARTED_MARK = MARKED_FUSION.replace(MARK, "$p$s")
_MARK_PARTS = "p:0.0:'expand.', s:0.0:'at_most_one=true'"
_OPEN_BY_PARTS = (
    "(p:0.0:'ensemble/router', s:0.0:'v1/open', a:1.0:/$p/$s?q=%28x%29%21%27c1%27)!'$a'"
)
_OPEN_BY_INPUT = "(a:1.0:/$input/v1/open?q=%28x%29%21%27c1%27)!'$a'"


def at_address(route: str, recipe: str) -> str:
    """A read of ``route`` whose percent-encoded query carries ``recipe``."""
    return f"{route}?q={percent(f"('x')!{quote(recipe)}", safe='')}"


def reading(address: str, recipe: str) -> str:
    """A read of the node's own ``address``, which evaluates the whole of ``recipe``."""
    joined = address if address.endswith("&") else f"{address}?"
    return f"{joined}q={percent(recipe, safe='')}"


def _nested(recipe: str, levels: int) -> str:
    for _ in range(levels):
        recipe = at_address(CANDIDATE_ROUTE, recipe)
    return recipe


def _spec(text: str) -> tuple[str, dict[str, object]]:
    """The text of the first Router spec in ``text``, and the spec."""
    begin = text.index('{"schema"')
    document, end = json.JSONDecoder().raw_decode(text, begin)
    return text[begin:end], document


def of_subset(name: str) -> str:
    """A block of the ``select="one"`` form whose spec is the ``select="all"`` one of the compiled
    contract ``name``."""
    own = block(llm_definition())
    subset, _ = _spec((_CONTRACTS / f"{name}.url4").read_text())
    return own.replace(_spec(own)[0], subset)


def by_reference(body: str) -> str:
    """``body`` with its Router's inline spec replaced by the reference of a prepared one (C2)."""
    text, spec = _spec(body)
    reference = {
        "schema": "screamingface.router-spec-ref.v1",
        **{key: spec[key] for key in ("router", "revision", "revision_scheme", "calls")},
        "definition_ref": {
            "contract": "router-input-ref-v1",
            "kind": "definition",
            "sha256": f"sha256:{'a' * 64}",
        },
    }
    return body.replace(text, json.dumps(reference, separators=(",", ":")))


def calling(route: str) -> str:
    """The block of ``router_1`` whose first branch calls ``route`` in place of its Model's."""
    return instead(f"/{MODELS['general']}?binding=model_1", f"{route}?binding=model_1")


def _second_branch(context: str, intent: str = "") -> str:
    """The block of ``router_1`` whose second branch has this ``context`` and ``intent``."""
    return instead("($router_1_admit.input)!'')!'$model_2'", f"({context})!'{intent}')!'$model_2'")


MORE_WORK = {
    "policy that selects a subset": of_subset("router_subset_ga_all"),
    "policy that selects a subset or a default": of_subset("router_subset_gd_default"),
    "branch that the word of another one opens": BLOCK.replace(
        "$router_1_open_c1*(", "$router_1_open_c0*("
    ),
    "branch that reads another branch": _second_branch("$router_1_c0"),
    "branch whose instruction reads another branch": _second_branch(
        "$router_1_admit.input", "$router_1_c0"
    ),
    "branch that reads another branch by name": _second_branch("$x").replace(
        ", router_1:0.0:", ", x:0.0:$router_1_c0, router_1:0.0:"
    ),
    "branch that evaluates a text of the block": within(f"x:0.0:{quote(TWO_MODELS)}").replace(
        f"/{MODELS['general']}?binding=model_1", "/v1?binding=model_1"
    ),
    **{
        f"branch that calls {route}": calling(route)
        for route in ("/route-answer", "/classify", "/syfthub", *_NODE_ROUTES)
    },
}
"""The blocks that `EXTRA_WORK` adds to: each runs, or can run, more than one selected Model."""

UNSEEN = {
    # A Candidate text that no Benchmark step reads makes no recipe known.
    **{
        f"{name} that is an answer beside a {kind} Candidate text": asked(
            route, "$p", f"candidate:0.0:{text}, "
        )
        for name, route in _EVALUATORS.items()
        for kind, text in {"plain": "'hi'", "empty": "''", "Router": quote(ROOT)}.items()
    },
    **{
        f"mark that an answer gives a {name} beside a Candidate text": asked(
            route, _COMPLETED_MARK, "candidate:0.0:'hi', "
        )
        for name, route in _EVALUATORS.items()
    },
    "answer as a recipe in a benchmark Candidate": link_candidate(
        asked(CORRECTIVE_MEMBER_ROUTE, "$p"), PROTOCOL
    ),
    "answer as a recipe in the Candidate of a runtime recipe": link_candidate(
        asked(CORRECTIVE_MEMBER_ROUTE, "$p"), RUNTIME_PROTOCOL
    ),
    "answer of the Candidate as a recipe": link_candidate(
        ORDINARY, f"(d:0.0:{CALLED}, a:1.0:{CANDIDATE_ROUTE}('y')!'$d')!'$a'"
    ),
    "recipe that a step makes of a Candidate built from parts": (
        f"({_MARK_PARTS}, candidate:0.0:{quote(_PARTED_MARK)}, "
        f"r:0.0:/benchmarks/step($candidate)!'', a:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
    ),
    # A step given only the Candidate passes it on, so what the Candidate states is read there.
    **{
        f"{name} that only a step passes on": (
            f"(candidate:0.0:{text}, r:0.0:/benchmarks/step($candidate)!'', "
            f"a:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
        )
        for name, text in {
            "root": quote(ROOT),
            "call of the node": quote("/v1('x')!'go'"),
            "malformed Candidate": quote(f"({OPEN}"),
        }.items()
    },
    # Only the run knows a Candidate's input, in every reading of its recipe.
    "address from the question that a step passes on": (
        f"(candidate:0.0:{quote(_OPEN_BY_INPUT)}, r:0.0:/benchmarks/step($candidate)!'', "
        f"a:1.0:{CANDIDATE_ROUTE}('ensemble/router')!'$r')!'$a'"
    ),
    "address from the question of a benchmark with a runtime recipe": link_candidate(
        _OPEN_BY_INPUT, RUNTIME_PROTOCOL
    ),
    "root that a Candidate call passes on": (
        f"(candidate:0.0:{quote(ROOT)}, r:0.0:{CANDIDATE_ROUTE}($candidate)!'', "
        f"a:1.0:{CALLED}, b:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
    ),
    "empty recipe beside a benchmark's root": (
        f"(candidate:0.0:{quote(ROOT)}, a:1.0:{CALLED}, b:1.0:{CANDIDATE_ROUTE}('y')!'')!'$a'"
    ),
    "recipe that a step makes of another text": (
        f"(candidate:0.0:{quote(ORDINARY)}, z:0.0:'x', "
        f"r:0.0:/benchmarks/step($z)!'', a:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
    ),
    "recipe that a step with an instruction makes": (
        f"(candidate:0.0:{quote(ORDINARY)}, "
        f"r:0.0:/benchmarks/step($candidate)!'x', a:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
    ),
    "recipe that a model makes of a Candidate": (
        f"(candidate:0.0:{quote(ORDINARY)}, "
        f"r:0.0:/openai/gpt($candidate)!'', a:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
    ),
    "recipe that a step makes of an answer": (
        f"(p:0.0:{ORDINARY}, candidate:0.0:$p, "
        f"r:0.0:/benchmarks/step($candidate)!'', a:1.0:{CANDIDATE_ROUTE}('y')!'$r')!'$a'"
    ),
    # A read by address: the scan reports the address and never reads the query as a recipe.
    **{
        f"{part} by parts at the address of a {name}": at_address(route, recipe)
        for name, route in _EVALUATORS.items()
        for part, recipe in {
            "step": _OPEN_BY_PARTS,
            "mark": f"({_MARK_PARTS}, b:0.0:{quote(_PARTED_MARK)}, "
            f"c:1.0:{CANDIDATE_ROUTE}('x')!'$b')!'$c'",
        }.items()
    },
    "step encoded in many addresses": _nested(OPEN, 10),
    "code address of a Candidate": f"({quote(ROOT)})!{CANDIDATE_ROUTE}",
    # The node's own address evaluates its whole call as an expression.
    **{
        f"{form} of {route}": url4
        for route in _NODE_ROUTES
        for form, url4 in {
            "call": f"{route}('x')!'go'",
            "address of a step": reading(route, OPEN),
            "address of a mark": reading(route, MARKED_FUSION),
            "address of a root": reading(route, ROOT),
            "address by parts": reading(route, _OPEN_BY_PARTS),
            "address of a recipe that an answer completes": reading(
                route, asked(CANDIDATE_ROUTE, "$p")
            ),
            "address of a recipe with an address from its question": reading(
                route, f"{CANDIDATE_ROUTE}('ensemble/router')!{quote(_OPEN_BY_INPUT)}"
            ),
            "address of a malformed recipe": reading(route, f"({OPEN}"),
            "address of another address": reading(route, reading(route, ORDINARY)),
            "address that an answer completes": (
                f"(p:0.0:{ORDINARY}, a:1.0:{reading(route, ORDINARY)}$p)!'$a'"
            ),
            "address that a Router processes": reading(
                f"{route}?processor=ensemble/router/v1/open&", ORDINARY
            ),
            "address with a mark in its query": reading(
                f"{route}?expand.at_most_one=true&", ORDINARY
            ),
            "address with a word after its recipe": f"{reading(route, ORDINARY)}&tone=formal",
            # The node joins such a word to the recipe with `;`, which this text does not show.
            "address with a word after a read": f"{reading(route, '/openai/gpt?q=hi')}&tone=formal",
            "address of a recipe that is not encoded": f"(a:1.0:{route}?q=/m('x')!'go')!'$a'",
            "address with no recipe": f"{route}?tone=formal",
            "named address": f"(a:1.0:{reading(route, OPEN)})!'$a'",
            "code address": f"('x')!{route}",
            "call in an iteration": f"('[1]')*(a:1.0:{route}('x')!'go')!'$a'",
            "call with an answer": f"(p:0.0:{ORDINARY}, a:1.0:{route}($p)!'$p')!'$a'",
            "call with a marked text": (
                f"(x:0.0:{quote(MARKED_FUSION)}, a:1.0:{route}($x)!'go')!'$a'"
            ),
            "call in a benchmark Candidate": link_candidate(f"{route}('x')!'go'", PROTOCOL),
        }.items()
    },
    "address of the node from two parts": "(p:0.0:'v', s:0.0:'1', a:1.0:/$p$s?q=%28x%29)!'$a'",
    "address of the node from cut words": "(s:0.0:'1', a:1.0:/v$s?q=%28x%29)!'$a'",
    "address of the node that an answer completes": (
        f"(p:0.0:{ORDINARY}, a:1.0:/v$p?q=%28x%29)!'$a'"
    ),
    # A fetch is work beside the root that a Benchmark runs.
    **{
        f"{name} beside a benchmark's root": (
            f"(candidate:0.0:{quote(ROOT)}, w:0.0:{fetch}, a:1.0:{CALLED})!'$a'"
        )
        for name, fetch in {
            "page": "https://a.example/x",
            "remote call": "url4://a.example/x('hi')!'go'",
            "holdings": "@",
        }.items()
    },
}
"""Starts that can run a Router, or a mark, that the scan of the start does not read."""

SEEN = {
    "prompt that quotes the node's address": (
        "/openai/gpt('see https://a.example/v1/x')!'Explain /v1?q=(x)'"
    ),
    "page beside a model": f"(w:0.0:https://a.example/x, a:1.0:{ORDINARY})!'$a $w'",
    "Candidate text beside a model": f"(candidate:0.0:'hi', a:1.0:{ORDINARY})!'$a'",
    "address that starts as the node's": "/v1x('hi')!'go'",
    # The node's own address states its whole recipe, which is read as the start itself is.
    **{
        f"{form} at {route}": url4
        for route in _NODE_ROUTES
        for form, url4 in {
            "model": reading(route, ORDINARY),
            "Fusion": reading(route, f"(a:1.0:{ORDINARY}, b:1.0:{ORDINARY})!'$a $b'"),
            "named model": f"(a:1.0:{reading(route, ORDINARY)})!'$a'",
            "model with a processor": f"({reading(f'{route}?processor=a/b.c&', ORDINARY)})!'$1'",
        }.items()
    },
}
"""Starts with no Router and no mark that look like one of `UNSEEN`."""

UNCOUNTED = {
    f"ADMIT that an answer completes in a {name}{beside}": asked(
        route, "/ensemble/router/v1/admit?binding=router_1&q=('hi')!'$p'", more
    )
    for name, route in _EVALUATORS.items()
    for beside, more in {"": "", " beside a Candidate text": "candidate:0.0:'hi', "}.items()
}
UNCOUNTED["Router in a Candidate the run completes"] = asked(
    CANDIDATE_ROUTE, ROOT.replace("Which", "$p")
)
"""Starts with an ADMIT that only the run completes: it counts no Router for one."""

# WHY: a case that changes nothing would pass for the wrong reason.
assert BLOCK not in MORE_WORK.values()

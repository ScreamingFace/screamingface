"""The parts that `router_admission_support` makes its URL4 starts of."""

from __future__ import annotations

from urllib.parse import quote as percent

from router_block_support import block
from router_support import fixed_definition

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.definition import candidate, link_candidate
from screamingface_engine.benchmarks.medxpert.definition import MEDXPERT
from screamingface_engine.world.router_steps import (
    ROUTER_ANSWER_ROUTE,
    ROUTER_MEMBER_ROUTE,
    ROUTER_OPEN_ROUTE,
)
from url4.core.render import render
from url4.wire.subrequest import quote_prompt as quote

BLOCK = block(fixed_definition())
MARK = "expand.at_most_one=true"
ORDINARY = "/openai/gpt('hi')!'go'"
PROTOCOL = render(candidate({"question": "What is 2+2?"}, case_id="c1", web_search=False))
RUNTIME_PROTOCOL = render(MEDXPERT.protocol(MEDXPERT.case_count))
"""A real benchmark that also runs a recipe only the run knows, made from its Candidate."""
CALLED = f"{CANDIDATE_ROUTE}('x')!'$candidate'"


def rooted(body: str = BLOCK, *more: str, intent: str = "$router_1_block") -> str:
    """The C15 root of ``router_1``: its block, and the block's result as the root's own."""
    return "(" + ", ".join([f"router_1_block:0.0:{body}", *more]) + f")!'{intent}'"


def inline(body: str = BLOCK) -> str:
    """The C13 inline entry, with the block's ``$`` escaped as the Client escapes them."""
    return f"{ROUTER_ANSWER_ROUTE}({{input: 'hi'}})!{quote(body.replace('$', '$$'))}"


def member(router: str = "router_1", source: str = "$router_1_block") -> str:
    return f"{ROUTER_MEMBER_ROUTE}?binding={router}&q=({source})!''"


def second(body: str = BLOCK) -> str:
    """``body`` as the block of Router ``router_2``."""
    return body.replace("router_1", "router_2")


def within(sources: str) -> str:
    """The block of ``router_1`` with more ``sources`` of its own, after the Router's."""
    body, _, result = BLOCK.rpartition(")!")
    return f"{body}, {sources})!{result}"


def candidate_of(recipe: str) -> str:
    """``recipe`` as the Candidate of a bare Candidate call, with no linked benchmark."""
    return f"{CANDIDATE_ROUTE}('x')!{quote(recipe)}"


def split(recipe: str, first: str, second: str) -> str:
    """``recipe`` as a bare Candidate whose text the root builds: no part spells the whole of
    ``first`` and ``second``."""
    built = recipe.replace(first + second, "$p$s")
    parts = f"p:0.0:'{first}', s:0.0:'{second}', b:0.0:{quote(built)}"
    return f"({parts}, c:1.0:{CANDIDATE_ROUTE}('x')!'$b')!'$c'"


def instead(old: str, new: str) -> str:
    """The block of ``router_1`` with its one ``old`` text replaced."""
    assert BLOCK.count(old) == 1, old
    return BLOCK.replace(old, new)


def by_address(path: str, call: str) -> str:
    """A read of ``path`` whose query carries ``call`` and one value only the run knows."""
    return f"d:0.0:{ORDINARY}, a:1.0:{path}?z=$d&q={percent(call, safe='')}"


def asked(route: str, recipe: str, more: str = "") -> str:
    """``recipe``, whose ``$p`` only the run knows, as the intent of a call to ``route``."""
    return f"(p:0.0:{ORDINARY}, {more}c:1.0:{route}('x')!{quote(recipe)})!'$c'"


def beside_candidate(step: str, more: str = "") -> str:
    """A benchmark of an ordinary Candidate whose protocol also runs ``step``, whose ``$p`` only
    the run knows."""
    sources = f"p:0.0:/benchmarks/step('x')!'go', {more}a:1.0:{CALLED}, b:1.0:{step}"
    return link_candidate(ORDINARY, f"({sources})!'$a $b'")


ROOT = rooted()
MARKED_FUSION = f"(a:1.0:/x('hi')!'go', *m:1.0:/y('hi')!'go';optional;{MARK})!'go'"
MEMBER = f"m:1.0:{member()}"
OPEN = f"{ROUTER_OPEN_ROUTE}('x')!'c1'"
FUSED_INLINE = f"(a:1.0:{inline()}, s:1.0:{ORDINARY})!'$a $s'"
# A call whose context holds a marked source: url4 keeps that context as text until it lowers it.
MARKED_CALL = f"/x(*m:1.0:/y('hi')!'go';optional;{MARK})!'hi'"
AFTER_A_MODEL = block(fixed_definition(), "$model_1")
TWO_MODELS = f"model_1:1.0:{ORDINARY}, model_2:1.0:{ORDINARY}"
READ_MODELS = "context_1:0.0:{question: 'hi', responses: [$model_1, $model_2]}"

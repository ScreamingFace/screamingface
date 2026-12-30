"""The Router limit of one submitted expression, checked before it is sent (C16).

FEATURE: Router Recipe extension (contracts C9, C16). The Engine runs at most 256 Router
declarations per run expression, and the SDK refuses the 257th before a Run exists.
STORY: as a caller, I learn that an expression holds too many Routers before anything is spent.

INVARIANT: a Router counts once by its position in the text the Engine executes (C9). A second use
of that text, an iteration row, a closed gate or an empty iteration does not change the count.
WHY url4's own inspector: it compiles the text as the Engine does, so prose that only looks like a
Router call does not count, and no second walker can drift from the grammar.
INVARIANT: this check refuses only what it proved. Text that does not parse, a carrier or an intent
that exists only at run time and a position the inspector cannot prove are left to the Engine, the
authority.
"""

from __future__ import annotations

from collections.abc import Collection
from types import MappingProxyType
from typing import Final

from url4.dag.execution_carriers import StaticCall, inspect_execution_carriers

from screamingface._evaluation.corrective import MEMBER_ROUTE, ROLE_ROUTE
from screamingface._evaluation.inline_router_checks import ANSWER_ROUTE
from screamingface._evaluation.router_definitions import _ROUTER, MAX_ROUTERS
from screamingface._evaluation.router_ir import ADMIT_ROUTE
from screamingface.errors import PlanningError

# docs/spec/2026-08-12-OME-802-benchmark-runtime.md:50 names the route that runs a Candidate.
_CANDIDATE_ROUTE: Final = "/benchmarks/candidate"
_RECIPE_INPUT: Final = frozenset({"input"})
_NESTED_INPUT: Final = frozenset({"_sf_recipe_input"})
# The routes that execute their intent as URL4 (C9), each with the input name it binds (C4).
# WHY one set per route: a name declared where nothing binds it makes the text that reads it look
# built at run time, and every Router inside that text would drop out of the count.
_EXECUTING_ROUTES: Final = MappingProxyType(
    {
        _CANDIDATE_ROUTE: _RECIPE_INPUT,
        ANSWER_ROUTE: _RECIPE_INPUT,
        MEMBER_ROUTE: _NESTED_INPUT,
        ROLE_ROUTE: _NESTED_INPUT,
    }
)


def check_evaluation_routers(*url4s: str) -> None:
    """Refuse an evaluation expression that declares more than 256 Routers.

    INVARIANT: each Candidate runs its own expression, so the count never adds two of them.
    """
    for url4 in url4s:
        _check(url4, frozenset())


def check_chat_routers(url4: str) -> None:
    """Refuse a chat recipe that declares more than 256 Routers.

    WHY its own entry: a chat recipe is a Candidate at the root, so the root reads ``$input``.
    """
    _check(url4, _RECIPE_INPUT)


def _check(url4: str, root_input: Collection[str]) -> None:
    count = _declared(url4, root_input)
    if count > MAX_ROUTERS:
        # INVARIANT: the message holds the two numbers and none of the caller's text.
        raise PlanningError(
            f"The submitted expression declares {count} Routers; the limit is {MAX_ROUTERS}",
            code="router_definition_invalid",
            permanent=True,
        )


def _declared(url4: str, root_input: Collection[str]) -> int:
    try:
        report = inspect_execution_carriers(
            url4,
            evaluator_routes=_EXECUTING_ROUTES,
            dynamic_env=root_input,
            include_authored_sites=True,
        )
    except RecursionError:
        # WHY: text too deep to inspect here is not proven to be over the limit.
        return 0
    if report.root_malformed:
        return 0
    sites = {call.authored_site for call in report.static_calls if _declares_router(call)}
    return len(sites - {None})


def _declares_router(call: StaticCall) -> bool:
    """Whether C9 reads ``call`` as a Router declaration; its path alone does not make it one.

    A read of the path, a reducer that names it, and a call without exactly one ``binding=router_N``
    declare nothing. An intent with a ``$`` is not literal, so the Engine judges it. The C2 envelope
    is not read: a declared Router with a broken envelope still counts.
    """
    return (
        call.path == ADMIT_ROUTE
        and call.dispatch_kind == "local_expression"
        and [name for name, _ in call.params] == ["binding"]
        and _ROUTER.fullmatch(call.params[0][1]) is not None
        and call.final_intent is not None
        and not call.has_raw_dollar
    )


__all__ = ["check_chat_routers", "check_evaluation_routers"]

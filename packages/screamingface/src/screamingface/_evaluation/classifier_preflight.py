"""The classifier catalogue preflight of an evaluation, before its Run is registered (C17).

FEATURE: the evaluation preflight of a scoring sf.Router, at the root or in any place that
``router_places`` names. STORY: as a researcher, an evaluation whose classifier my Engine cannot
run is refused before a Run exists, so no Case and no sibling Model spends anything.

The runners call it last, after the capability check and every other preflight. It reads
``GET /v1/classifiers`` once for the whole plan, and only for a plan with a scoring classifier.
A row is held to the same fit as the inline call's (``inline_router_checks``), with one part left
to the Engine: ``max_text_chars`` limits one question, and an evaluation has a question per Case.
INVARIANT (C13): a replay from a frozen copy never comes here: it reads the sealed scores.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Sequence
from typing import TYPE_CHECKING, NoReturn

from screamingface._evaluation.candidate import _children
from screamingface._evaluation.inline_router_checks import _CATALOG_PATH, _fits
from screamingface._evaluation.router_decision import checked_decision_routers
from screamingface._evaluation.router_member import checked_member_routers
from screamingface._evaluation.router_places import places_router
from screamingface._evaluation.router_topology import checked_router
from screamingface._surface.router import Router, ScoringClassifier
from screamingface.errors import PlanningError
from screamingface.recipe import Recipe

if TYPE_CHECKING:
    from screamingface._engine.classifiers import ClassifierInfo
    from screamingface._evaluation.model import Candidate
    from screamingface.reducer import Reducer

# The Client's catalogue reader: the usable rows, read fresh.
type _SyncClassifierReading = Callable[[], Sequence[ClassifierInfo]]
type _AsyncClassifierReading = Callable[[], Awaitable[Sequence[ClassifierInfo]]]


def recipe_routers(recipes: Sequence[Recipe]) -> tuple[Router, ...]:
    """Every Router the authored Recipes hold, in author order."""

    return tuple(router for recipe in recipes for router in _routers(recipe))


def _routers(value: Recipe | Reducer) -> Iterator[Router]:
    if isinstance(value, Router):
        yield value
    elif isinstance(value, Recipe):
        for child in _children(value):
            yield from _routers(child)


def url4_routers(candidate: Candidate) -> tuple[Router, ...]:
    """Every Router a decoded evaluation url4 holds, rebuilt from its checked definition."""

    # WHY the kinds first: a url4 with no Router is not decoded a second time.
    if candidate.kind != "router" and not places_router(candidate):
        return ()
    # WHY lazy: that module imports the evaluation readers, which import this one.
    from screamingface.url4 import _decode_candidate

    decoded = _decode_candidate(candidate.url4)
    routes = {name: call.model for name, call in decoded.calls.items()}
    if candidate.kind == "router":
        return (checked_router(decoded.candidate, decoded.topology, routes)[0],)
    placed = checked_member_routers(decoded.candidate, decoded.topology, routes)
    placed |= checked_decision_routers(decoded.candidate, decoded.topology, routes)
    return tuple(placed.values())


def preflight_classifiers_sync(
    routers: Sequence[Router], read: _SyncClassifierReading | None
) -> None:
    """Refuse a plan with a scoring classifier the Engine cannot run; any other reads nothing.

    INVARIANT: a scoring classifier with no reader fails closed instead of registering unchecked.
    """

    scoring = _scoring(routers)
    if not scoring:
        return
    if read is None:
        _no_reader(scoring)
    _check(scoring, read())


async def preflight_classifiers_async(
    routers: Sequence[Router], read: _AsyncClassifierReading | None
) -> None:
    """The async twin of ``preflight_classifiers_sync``."""

    scoring = _scoring(routers)
    if not scoring:
        return
    if read is None:
        _no_reader(scoring)
    _check(scoring, await read())


type _Scoring = tuple[Router, ScoringClassifier]


def _scoring(routers: Sequence[Router]) -> list[_Scoring]:
    return [
        (router, router.classifier)
        for router in routers
        if isinstance(router.classifier, ScoringClassifier)
    ]


def _check(scoring: Sequence[_Scoring], rows: Sequence[ClassifierInfo]) -> None:
    # INVARIANT (C17): the reader keeps no row of a repeated ID, so an ID names one row here.
    listed = {row.id: row for row in rows}
    for router, classifier in scoring:
        route = _route(classifier)
        row = listed.get(route)
        if row is None:
            raise _refused(
                f"The SF Engine lists no usable classifier {route!r}, which sf.Router "
                f"{router.name!r} needs",
                "routing_profile_not_found",
                route,
            )
        # WHY zero characters: no Case's question is known here; ADMIT checks each one.
        if not _fits(row, router, 0, classifier.instructions):
            raise _refused(
                f"Classifier {route!r} cannot take sf.Router {router.name!r}: its contract or "
                "limits do not fit the candidates or their text",
                "routing_profile_mismatch",
                route,
            )


def _route(classifier: ScoringClassifier) -> str:
    # WHY no leading slash: the compiled definition drops it, so the Engine is asked for this ID.
    return classifier.classifier.removeprefix("/")


def _no_reader(scoring: Sequence[_Scoring]) -> NoReturn:
    raise _refused(
        "this Evaluation needs the SF Engine classifier catalogue, but no classifier reader is "
        "configured",
        "routing_profile_not_found",
        _route(scoring[0][1]),
    )


def _refused(message: str, code: str, route: str) -> PlanningError:
    return PlanningError(
        message,
        code=code,
        permanent=True,
        details={"path": _CATALOG_PATH, "classifier": route},
    )


__all__ = [
    "preflight_classifiers_async",
    "preflight_classifiers_sync",
    "recipe_routers",
    "url4_routers",
]

"""The classifier catalogue preflight of an evaluation with a scoring sf.Router (C17).

FEATURE: the evaluation preflight of a scoring classifier, for a root Router and for a direct
member of the root Fusion. An evaluation that will run a ``sf.ScoringClassifier`` reads
``GET /v1/classifiers`` once, fresh, after every other check and before it registers the Run. No
usable row is ``routing_profile_not_found``; a row that cannot take the Router is
``routing_profile_mismatch``: the codes of the inline call and of the Engine's ADMIT.
STORY: as a researcher, an evaluation whose classifier my Engine cannot run is refused before a
Run exists, so no Case and no sibling Model spends anything.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from _inline_router_fixtures import (
    CLASSIFIERS,
    INSTRUCTIONS,
    SCORER,
    Root,
    choice_router,
    choice_row,
    regex_router,
    scoring_router,
    text_row,
)
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    MODELS,
    ROUTER_ID,
    Reached,
    document,
    gate,
    linked,
    model,
    router,
)
from _router_member_fixtures import fusion
from test_router_capability_gate import _missing, _submitted

import screamingface as sf
from screamingface.errors import AuthenticationError, EngineUnavailableError, PlanningError

PLACEMENT_ID = "router-placement-v1"
_ALL = (ROUTER_ID, FROZEN_ID, PLACEMENT_ID)
_CATALOG = {"path": "/v1/classifiers", "classifier": SCORER}
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
_CAPTURE = pytest.mark.parametrize("capture", [False, True], ids=["plain", "capture"])


def _root(value: sf.Router) -> sf.Recipe:
    return value


def _member(value: sf.Router) -> sf.Recipe:
    return fusion([value, "provider/general"], "provider/code")


def _last_member(value: sf.Router) -> sf.Recipe:
    return fusion(["provider/general", value], "provider/code")


_PLACED = pytest.mark.parametrize("place", [_root, _member], ids=["root", "member"])
type Place = Callable[[sf.Router], sf.Recipe]


def scored_by(classifier: str, name: str) -> sf.Router:
    """A fixed-label scoring Router named ``name`` over the routes the fake Engine lists."""

    return sf.Router(
        classifier=sf.ScoringClassifier(classifier),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={"general": {"model": "provider/general"}, "code": {"model": "provider/code"}},
        name=name,
    )


def engine_of(rows: object, *ids: str) -> Root:
    """The Engine that advertises ``ids`` (every Router ID by default) and lists ``rows``."""

    return Root(rows, capabilities=(document(*(ids or _ALL)),))


def submission(recipe: sf.Recipe, *, raw: bool, **options: Any) -> dict[str, Any]:
    if raw:
        return {"candidates": linked(recipe), **options}
    return {"candidates": recipe, "benchmark": "fixture", **options}


def outcome(engine: Root, value: dict[str, Any], *, asynchronous: bool) -> object:
    (result,) = _submitted(engine, [value], asynchronous=asynchronous)
    return result


def assert_stopped_at_the_catalogue(engine: Root, *, raw: bool) -> None:
    """The catalogue read is the last request: once, after the capabilities, with no Run."""

    assert engine.log[-1] == CLASSIFIERS, engine.log
    assert engine.log.count(CLASSIFIERS) == 1
    assert "register" not in engine.log and "register detached" not in engine.log
    if raw:
        assert engine.log == [CAPABILITIES, CLASSIFIERS]
    else:
        assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]


# --- no usable row -------------------------------------------------------------------------------

_NOT_FOUND: dict[str, list[dict[str, object]]] = {
    "missing": [],
    "other-id": [{**text_row(), "id": "other/clf"}],
    "duplicate": [text_row(), text_row()],
    "duplicate-beside-unusable": [text_row(), text_row(max_labels=0)],
    "limit-out-of-range": [text_row(max_labels=0)],
    "unknown-limit-key": [text_row(max_tokens=5)],
    "unknown-limits-contract": [text_row(contract="classifier-limits-v2")],
    "unknown-input-contract": [{**text_row(), "input_contracts": ["image"]}],
}


@_TWINS
@_CAPTURE
@_FORMS
@_PLACED
@pytest.mark.parametrize("rows", list(_NOT_FOUND.values()), ids=list(_NOT_FOUND))
def test_a_classifier_with_no_usable_row_stops_before_registration(
    rows: list[dict[str, object]], place: Place, raw: bool, capture: bool, asynchronous: bool
) -> None:
    engine = engine_of(rows)
    value = submission(place(scoring_router()), raw=raw, capture=capture)

    refused = outcome(engine, value, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("routing_profile_not_found", True)
    assert refused.details == _CATALOG
    assert_stopped_at_the_catalogue(engine, raw=raw)


# --- a usable row that cannot take the Router ----------------------------------------------------

_FIXED = {
    "null-limits": {**text_row(), "limits": None},
    "labels": text_row(max_labels=1),
    "label-bytes": text_row(max_label_bytes=6),
    "choice-only": choice_row(),
}
_CHOICE = {
    "null-limits": {**text_row(), "limits": None},
    "labels": choice_row(max_labels=1, max_options=1),
    "label-bytes": choice_row(max_label_bytes=6),
    "options": choice_row(max_options=1),
    "description-chars": choice_row(max_description_chars=len("Programming questions") - 1),
    "instructions-chars": choice_row(max_instructions_chars=len(INSTRUCTIONS) - 1),
    "text-only": text_row(),
}


@_TWINS
@_CAPTURE
@_FORMS
@_PLACED
@pytest.mark.parametrize(
    ("build", "row"),
    [(scoring_router, row) for row in _FIXED.values()]
    + [(choice_router, row) for row in _CHOICE.values()],
    ids=[f"fixed-{name}" for name in _FIXED] + [f"choice-{name}" for name in _CHOICE],
)
def test_a_row_that_cannot_take_the_router_stops_before_registration(
    build: Callable[[], sf.Router],
    row: dict[str, object],
    place: Place,
    raw: bool,
    capture: bool,
    asynchronous: bool,
) -> None:
    engine = engine_of([row])
    value = submission(place(build()), raw=raw, capture=capture)

    refused = outcome(engine, value, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("routing_profile_mismatch", True)
    assert refused.details == _CATALOG
    assert_stopped_at_the_catalogue(engine, raw=raw)


# --- a row that takes the Router -----------------------------------------------------------------


@_TWINS
@_CAPTURE
@_FORMS
@pytest.mark.parametrize("place", [_root, _member, _last_member], ids=["root", "first", "last"])
@pytest.mark.parametrize(
    ("build", "row"),
    [
        (scoring_router, text_row()),
        (scoring_router, {**choice_row(), "input_contracts": ["text", "choice"]}),
        (choice_router, choice_row()),
    ],
    ids=["fixed-text", "fixed-on-both", "choice"],
)
def test_a_row_at_the_exact_bounds_reaches_registration_after_one_read(
    build: Callable[[], sf.Router],
    row: dict[str, object],
    place: Place,
    raw: bool,
    capture: bool,
    asynchronous: bool,
) -> None:
    engine = engine_of([{**text_row(), "id": "other/clf"}, row])
    value = submission(place(build()), raw=raw, capture=capture)

    reached = outcome(engine, value, asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log[-2:] == [CLASSIFIERS, "register"]
    assert engine.log.count(CLASSIFIERS) == 1


@_TWINS
@_FORMS
def test_the_question_bound_is_left_to_the_engine(raw: bool, asynchronous: bool) -> None:
    # WHY: `max_text_chars` limits one question, and an evaluation has a question per Case, which
    # this SDK does not hold; ADMIT checks each one.
    engine = engine_of([text_row(max_text_chars=1)])

    reached = outcome(engine, submission(scoring_router(), raw=raw), asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log[-2:] == [CLASSIFIERS, "register"]


@_TWINS
@_FORMS
@_PLACED
def test_a_detached_evaluation_is_checked_before_its_registration(
    place: Place, raw: bool, asynchronous: bool
) -> None:
    value = submission(place(scoring_router()), raw=raw, detach=True)
    refused_engine, passed_engine = engine_of([]), engine_of([text_row()])

    refused = outcome(refused_engine, value, asynchronous=asynchronous)
    reached = outcome(passed_engine, value, asynchronous=asynchronous)

    assert isinstance(refused, PlanningError) and refused.code == "routing_profile_not_found"
    assert_stopped_at_the_catalogue(refused_engine, raw=raw)
    assert isinstance(reached, Reached), reached
    assert passed_engine.log[-2:] == [CLASSIFIERS, "register detached"]


@_TWINS
@_FORMS
@_PLACED
def test_a_leading_slash_names_the_same_catalogue_row(
    place: Place, raw: bool, asynchronous: bool
) -> None:
    # WHY: both spellings compile to one url4, so the Engine sees one classifier.
    value = submission(place(scored_by(f"/{SCORER}", "slashed")), raw=raw)
    passed_engine, refused_engine = engine_of([text_row()]), engine_of([])

    reached = outcome(passed_engine, value, asynchronous=asynchronous)
    refused = outcome(refused_engine, value, asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert isinstance(refused, PlanningError), refused
    assert refused.details == _CATALOG


# --- every scoring Router of the plan, one read --------------------------------------------------


def _two_members() -> sf.Recipe:
    return fusion([scored_by(SCORER, "one"), scored_by("standin/other", "two")], "provider/code")


def _two_candidates() -> list[sf.Recipe]:
    return [model(), scored_by(SCORER, "one"), scored_by("standin/other", "two")]


_SEVERAL: dict[str, Callable[[], dict[str, Any]]] = {
    "two-members": lambda: submission(_two_members(), raw=False),
    "two-members-raw": lambda: submission(_two_members(), raw=True),
    "two-candidates": lambda: {"candidates": _two_candidates(), "benchmark": "fixture"},
}


@_TWINS
@pytest.mark.parametrize("build", list(_SEVERAL.values()), ids=list(_SEVERAL))
@pytest.mark.parametrize("listed", [SCORER, "standin/other"], ids=["first", "second"])
def test_every_scoring_router_needs_its_own_row_from_one_read(
    build: Callable[[], dict[str, Any]], listed: str, asynchronous: bool
) -> None:
    rows = {name: {**text_row(), "id": name} for name in (SCORER, "standin/other")}
    absent = next(name for name in rows if name != listed)
    refused_engine, passed_engine = engine_of([rows[listed]]), engine_of(list(rows.values()))

    refused = outcome(refused_engine, build(), asynchronous=asynchronous)
    reached = outcome(passed_engine, build(), asynchronous=asynchronous)

    assert isinstance(refused, PlanningError), refused
    assert refused.details == {"path": "/v1/classifiers", "classifier": absent}
    assert refused_engine.log.count(CLASSIFIERS) == 1
    assert isinstance(reached, Reached), reached
    assert passed_engine.log.count(CLASSIFIERS) == 1


# --- the other refusals keep their place ---------------------------------------------------------


@_TWINS
@_CAPTURE
@_FORMS
@_PLACED
def test_a_missing_capability_is_refused_before_the_catalogue_is_read(
    place: Place, raw: bool, capture: bool, asynchronous: bool
) -> None:
    engine = engine_of([], "e4c-branch-v1")
    value = submission(place(scoring_router()), raw=raw, capture=capture)

    refused = outcome(engine, value, asynchronous=asynchronous)

    assert ROUTER_ID in str(_missing(refused))
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


class _NoDetails(Root):
    """An Engine that can describe no Model: the parameter preflight refuses the plan."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/model-parameters":
            return super().__call__(request)
        self.log.append("GET /v1/model-parameters")
        return httpx.Response(404)


@_TWINS
@_PLACED
def test_a_model_refusal_still_comes_before_the_classifier_refusal(
    place: Place, asynchronous: bool
) -> None:
    unlisted = sf.Router(
        classifier=sf.ScoringClassifier(SCORER),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={"general": {"model": "absent/model"}, "code": {"model": "provider/code"}},
    )
    engine = _NoDetails([], capabilities=(document(*_ALL),))

    refused = outcome(engine, submission(place(unlisted), raw=False), asynchronous=asynchronous)

    assert isinstance(refused, PlanningError), refused
    assert refused.code == "model_unavailable"
    assert CLASSIFIERS not in engine.log and "register" not in engine.log


@_TWINS
@_FORMS
@pytest.mark.parametrize(
    ("answer", "kind", "code"),
    [
        (lambda: httpx.Response(200, content=b"not json"), PlanningError, "engine_contract_error"),
        (lambda: httpx.Response(404), PlanningError, "engine_contract_error"),
        (lambda: httpx.Response(503), PlanningError, "engine_contract_error"),
        (lambda: httpx.ConnectError("down"), EngineUnavailableError, "engine_unreachable"),
        (lambda: httpx.Response(401), AuthenticationError, "authentication_required"),
        (lambda: httpx.Response(403), AuthenticationError, "authentication_required"),
    ],
    ids=["malformed", "404", "503", "offline", "401", "403"],
)
def test_a_failed_catalogue_read_is_the_readers_refusal_before_registration(
    answer: Callable[[], object], kind: type[Exception], code: str, raw: bool, asynchronous: bool
) -> None:
    engine = engine_of(answer())

    refused = outcome(engine, submission(scoring_router(), raw=raw), asynchronous=asynchronous)

    assert type(refused) is kind, refused
    assert getattr(refused, "code", None) == code
    assert_stopped_at_the_catalogue(engine, raw=raw)


# --- the plans that need no row never ask --------------------------------------------------------

_UNSCORED: dict[str, Callable[[], sf.Recipe]] = {
    "model": model,
    "gate": gate,
    "plain-fusion": lambda: fusion(["provider/general", "provider/code"], "provider/code"),
    "llm-router": router,
    "regex-router": regex_router,
    "llm-member": lambda: _member(router()),
    "regex-member": lambda: _member(regex_router()),
}


@_TWINS
@_CAPTURE
@_FORMS
@pytest.mark.parametrize("build", list(_UNSCORED.values()), ids=list(_UNSCORED))
def test_a_plan_with_no_scoring_classifier_reads_no_catalogue(
    build: Callable[[], sf.Recipe], raw: bool, capture: bool, asynchronous: bool
) -> None:
    engine = engine_of([])

    reached = outcome(
        engine, submission(build(), raw=raw, capture=capture), asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert CLASSIFIERS not in engine.log
    assert engine.log[-1] == "register"

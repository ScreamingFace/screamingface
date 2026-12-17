"""What `Client.route_answer` checks for a sf.Router before its one paid root GET (C13, C12, C16,
C17).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher, I pass my sf.Router and one
question; a Router my Engine cannot run, a call whose root target is too long, or a classifier that
cannot take the question is refused before a capability is minted or anything is billed.

INVARIANT (order): local checks (shape, the subset rule, UTF-8, the final encoded root target with
its path prefix), then the fresh capability read, then the classifier catalogue for a scoring
classifier only, then one capability and one root GET. Every refusal here is a `PlanningError`
(or its `EngineCapabilityError` subtype); a catalogue read failure keeps the category it has
everywhere else.
"""

from __future__ import annotations

import httpx
import pytest
from _inline_router_fixtures import (
    CLASSIFIERS,
    INSTRUCTIONS,
    LIMIT,
    MINT,
    MODELS,
    QUESTION,
    ROOT,
    SCORER,
    Root,
    answered,
    ask,
    choice_router,
    choice_row,
    model_router,
    regex_router,
    scoring_router,
    subset_router,
    text_row,
)
from _router_capability_fixtures import CAPABILITIES, ENGINE_URL, ROUTER_ID, document, router

import screamingface as sf
from screamingface._engine import root_get
from screamingface.errors import (
    AuthenticationError,
    EngineCapabilityError,
    EngineUnavailableError,
    PlanningError,
)

_CATALOG = {"path": "/v1/classifiers", "classifier": SCORER}


def _target(question: str) -> int:
    """The bytes of the root target the call sends for ``question``: its path and query."""

    engine = Root((), answered())
    assert isinstance(ask(engine, router(), question), sf.RouterAnswer)
    (request,) = engine.root_requests
    return len(request.url.raw_path)


def _sized(target: int) -> str:
    """A question whose root target measures exactly ``target`` bytes, padded with ASCII.
    WHY measured: the oracle is the request the SDK sends, so the test pins the measure and the
    limit, not the composition."""

    base = _target("a")
    return "a" * (1 + target - base)


def test_the_root_target_takes_its_limit_and_refuses_one_byte_more() -> None:
    assert _target(_sized(LIMIT)) == LIMIT
    engine = Root()

    refused = ask(engine, router(), _sized(LIMIT + 1))

    # WHY counted on the encoded target (C16): the Engine refuses `path?query` above 16 KiB with a
    # 414 after it has authenticated the caller; counting characters would let it refuse what
    # passed here. Refused before any request: no capability, no GET.
    assert type(refused) is PlanningError
    assert (refused.code, refused.status, refused.permanent) == ("uri_too_long", None, True)
    assert refused.details == {"encoded_bytes": LIMIT + 1, "limit_bytes": LIMIT}
    assert "a" * 64 not in refused.message
    assert engine.log == []


def test_an_engine_path_prefix_would_count_toward_the_root_target() -> None:
    expression = "a" * (LIMIT - len("/?q="))

    # WHY: a prefix travels in the request target, and an edge that keeps it counts it too. The
    # Client takes an origin only today, so this pins the bound for the day it takes a prefix.
    assert root_get.root_path(ENGINE_URL, expression) == f"/?q={expression}"
    with pytest.raises(PlanningError) as refused:
        root_get.root_path(f"{ENGINE_URL}/sf", expression)
    assert refused.value.details == {"encoded_bytes": LIMIT + len("/sf"), "limit_bytes": LIMIT}


_ALPHABETS = {
    "latin": "é",
    "astral": "\U0001f600",
    "apostrophe": "'",
    "double-quote": '"',
    "backslash": "\\",
    "newline": "\n",
    "dollar": "$",
    "plus": "+",
}


@pytest.mark.parametrize("unit", list(_ALPHABETS.values()), ids=list(_ALPHABETS))
def test_the_bound_counts_each_character_as_it_is_encoded(unit: str) -> None:
    question = unit * 200
    sent = _target(question)
    engine = Root()

    refused = ask(engine, router(), question + "a" * (LIMIT - sent + 1))

    assert type(refused) is PlanningError
    assert refused.details == {"encoded_bytes": LIMIT + 1, "limit_bytes": LIMIT}
    assert engine.log == []


def test_a_question_utf8_cannot_encode_is_refused_before_any_request() -> None:
    engine = Root()

    refused = ask(engine, router(), "a\ud800b")

    assert type(refused) is PlanningError
    assert (refused.code, refused.permanent) == ("invalid_request", True)
    assert refused.details == {"field": "input"}
    assert engine.log == []


@pytest.mark.parametrize(
    "general",
    [
        sf.Model("provider/general", prompt="x" * (64 * 1024)),
        sf.Model("provider/general", params={"stop": "a\ud800b"}),
    ],
    ids=["definition-over-64-kib", "lone-surrogate-parameter"],
)
def test_a_router_definition_the_engine_cannot_read_is_refused_before_any_request(
    general: sf.Model,
) -> None:
    engine = Root()

    refused = ask(engine, model_router(general), QUESTION)

    assert type(refused) is PlanningError
    assert (refused.code, refused.permanent) == ("invalid_request", True)
    assert refused.details == {"field": "definition"}
    assert engine.log == []


def test_subset_with_vote_is_refused_locally_with_the_existing_recipe_code() -> None:
    engine = Root()
    profile = subset_router()
    held = sf.Router(
        classifier=profile.classifier,
        policy=profile.policy,
        select="all",
        candidates={label: {"model": model} for label, model, _ in profile.candidates},
        synthesizer=sf.Vote(),
        quorum="all",
    )

    refused = ask(engine, held, QUESTION)

    assert type(refused) is PlanningError
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert engine.log == []


def test_a_router_with_an_input_that_is_not_text_is_a_type_error_before_any_request() -> None:
    engine = Root()
    with sf.Client(engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine)) as session:
        with pytest.raises(TypeError):
            session.route_answer(router(), b"question")  # type: ignore[call-overload]
        with pytest.raises(TypeError):
            session.route_answer(router=router(), question=QUESTION)  # type: ignore[call-overload]
    assert engine.log == []


def test_a_router_reads_the_capabilities_before_anything_else() -> None:
    engine = Root([text_row()], capabilities=(document(),))

    refused = ask(engine, scoring_router(), QUESTION)

    assert isinstance(refused, EngineCapabilityError)
    assert (refused.code, refused.permanent) == ("engine_capability_missing", True)
    assert refused.details == {"path": "/v1/capabilities", "missing": [ROUTER_ID]}
    assert engine.log == [CAPABILITIES]


@pytest.mark.parametrize("profile", [router(), regex_router()], ids=["model", "regex"])
def test_a_selector_router_reaches_the_root_without_a_catalogue_or_model_read(
    profile: sf.Router,
) -> None:
    engine = Root((), answered())

    answer = ask(engine, profile, QUESTION)

    assert isinstance(answer, sf.RouterAnswer)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    ("profile", "row"),
    [
        (scoring_router(), text_row()),
        (scoring_router(), {**choice_row(), "input_contracts": ["text", "choice"]}),
        (choice_router(), choice_row()),
    ],
    ids=["fixed-text", "fixed-on-both", "choice"],
)
def test_a_scoring_classifier_that_takes_the_question_reaches_the_root(
    profile: sf.Router, row: dict[str, object]
) -> None:
    engine = Root([row], answered())

    answer = ask(engine, profile, QUESTION)

    assert isinstance(answer, sf.RouterAnswer)
    assert engine.log == [CAPABILITIES, CLASSIFIERS, MINT, ROOT]
    assert MODELS not in engine.log


_NOT_FOUND = {
    "missing": [],
    "other-id": [{**text_row(), "id": "other/clf"}],
    "duplicate": [text_row(), text_row()],
    "unusable": [text_row(max_labels=0)],
}


@pytest.mark.parametrize("rows", list(_NOT_FOUND.values()), ids=list(_NOT_FOUND))
def test_a_classifier_with_no_usable_row_is_not_found(rows: list[dict[str, object]]) -> None:
    engine = Root(rows)

    refused = ask(engine, scoring_router(), QUESTION)

    assert type(refused) is PlanningError
    assert (refused.code, refused.permanent) == ("routing_profile_not_found", True)
    assert refused.details == _CATALOG
    assert engine.log == [CAPABILITIES, CLASSIFIERS]


_FIXED_MISMATCH = {
    "no-limits": {**text_row(), "limits": None},
    "labels": text_row(max_labels=1),
    "label-bytes": text_row(max_label_bytes=6),
    "text-chars": text_row(max_text_chars=len(QUESTION) - 1),
    "choice-only": choice_row(),
}
_CHOICE_MISMATCH = {
    "labels": choice_row(max_labels=1, max_options=1),
    "label-bytes": choice_row(max_label_bytes=6),
    "text-chars": choice_row(max_text_chars=len(QUESTION) - 1),
    "options": choice_row(max_options=1),
    "description-chars": choice_row(max_description_chars=len("Programming questions") - 1),
    "instructions-chars": choice_row(max_instructions_chars=len(INSTRUCTIONS) - 1),
    "text-only": text_row(),
}


@pytest.mark.parametrize(
    ("profile", "row"),
    [(scoring_router(), row) for row in _FIXED_MISMATCH.values()]
    + [(choice_router(), row) for row in _CHOICE_MISMATCH.values()],
    ids=[f"fixed-{name}" for name in _FIXED_MISMATCH]
    + [f"choice-{name}" for name in _CHOICE_MISMATCH],
)
def test_a_row_that_cannot_take_the_call_is_a_mismatch(
    profile: sf.Router, row: dict[str, object]
) -> None:
    engine = Root([row])

    refused = ask(engine, profile, QUESTION)

    # WHY the ADMIT codes: the same condition gives the same code whether this check or the
    # Engine's ADMIT refuses it.
    assert type(refused) is PlanningError
    assert (refused.code, refused.permanent) == ("routing_profile_mismatch", True)
    assert refused.details == _CATALOG
    assert QUESTION not in refused.message
    assert engine.log == [CAPABILITIES, CLASSIFIERS]


@pytest.mark.parametrize(
    ("answer", "kind", "code"),
    [
        (httpx.Response(200, content=b"not json"), PlanningError, "engine_contract_error"),
        (httpx.Response(503), PlanningError, "engine_contract_error"),
        (httpx.ConnectError("down"), EngineUnavailableError, "engine_unreachable"),
        (httpx.Response(401), AuthenticationError, "authentication_required"),
        (httpx.Response(403), AuthenticationError, "authentication_required"),
    ],
    ids=["malformed", "server-error", "transport", "401", "403"],
)
def test_a_catalogue_read_failure_keeps_its_category(
    answer: object, kind: type[Exception], code: str
) -> None:
    engine = Root(answer)

    refused = ask(engine, scoring_router(), QUESTION)

    assert type(refused) is kind
    assert getattr(refused, "code", None) == code
    assert engine.log == [CAPABILITIES, CLASSIFIERS]

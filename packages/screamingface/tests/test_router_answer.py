"""`client.route_answer(router, question)` returns the typed `sf.RouterAnswer` over one root GET
(C13, C5).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher, I pass my sf.Router and
one question and get back the answer with how it was routed: the route, the selected labels and
Models, the classifier's evidence, the policy and its reason.

INVARIANT (C13): every routing field comes from the `router-answer.v1` envelope (its C5 record),
never from the authored Router. This entry registers no Run, so `run_id` is None: a capability's
topic is never published as a Run ID. One capability is minted and one authenticated
`GET /?q=` carries the C13 expression; nothing touches `POST /runs`.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import httpx
import pytest
import url4
from _inline_router_fixtures import (
    ANSWER,
    MINT,
    QUESTION,
    ROOT,
    TOKEN,
    Root,
    ask,
    sent_q,
)
from _route_answer_fixtures import ok, route
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import (
    CLASSIFIER,
    CODE,
    FALLBACK,
    MATH,
    REV,
    SCHEME,
    decision,
    default_route,
    envelope,
    no_selection,
    subset,
    synthesis,
)
from url4.core.quoted import unquote_text

import screamingface as sf
from screamingface.routing import RoutedAnswer


def _answered(record: dict[str, Any], status: str = "answered", **fields: Any) -> object:
    body = envelope(record, None if status == "abstained" else ANSWER, **fields)
    return ask(Root((), httpx.Response(200, text=body)), router())


def test_an_answered_route_is_projected_field_by_field_with_no_run_id() -> None:
    answer = _answered(decision())

    assert answer == sf.RouterAnswer(
        status="answered",
        answer=ANSWER,
        abstain_reason=None,
        route="selected",
        selected=(("code", CODE),),
        selected_model=CODE,
        evidence=sf.RouterScoreEvidence(
            model=CLASSIFIER,
            contract="classification-scores-v1",
            scores=(sf.LabelScore("code", 0.9), sf.LabelScore("math", 0.1)),
        ),
        policy=sf.RouterDecisionPolicy(match="best", select="one"),
        reason="unique_max",
        quorum=None,
        synthesis=None,
        revision=REV,
        revision_scheme=SCHEME,
        run_id=None,
    )


def test_a_default_route_names_the_default_model() -> None:
    answer = _answered(default_route())

    assert isinstance(answer, sf.RouterAnswer)
    assert (answer.route, answer.selected, answer.selected_model) == ("default", (), FALLBACK)
    assert answer.reason == "tie"


def test_no_selection_abstains_with_selector_evidence() -> None:
    answer = _answered(no_selection(), "abstained", abstain="no_selection")

    assert isinstance(answer, sf.RouterAnswer)
    assert (answer.status, answer.answer, answer.abstain_reason) == (
        "abstained",
        None,
        "no_selection",
    )
    assert (answer.route, answer.selected, answer.selected_model) == ("none", (), None)
    assert answer.evidence == sf.RouterSelectorEvidence(
        source="regex", labels=(), unknown=(), parse="no_match"
    )
    assert answer.policy == sf.RouterDecisionPolicy(match="exact", select="one")
    assert answer.run_id is None


def test_a_subset_vote_carries_its_quorum_and_synthesis() -> None:
    answer = _answered(subset(synthesis("vote", "answered"), "answered"))

    assert isinstance(answer, sf.RouterAnswer)
    assert answer.selected == (("math", MATH), ("code", CODE))
    # WHY None: `selected_model` names one Model, and a subset answer has none (C13).
    assert answer.selected_model is None
    assert answer.quorum == sf.RouterQuorum(floor=2, selected=2, answered=2)
    assert answer.synthesis == sf.RouterSynthesis(kind="vote", status="answered", reason=None)
    assert answer.policy == sf.RouterDecisionPolicy(match="exact", select="all")


def test_an_abstained_synthesis_keeps_its_reason() -> None:
    record = subset(synthesis("vote", "abstained", "no_votes"), "abstained")

    answer = _answered(record, "abstained", abstain="no_votes")

    assert isinstance(answer, sf.RouterAnswer)
    assert (answer.status, answer.abstain_reason) == ("abstained", "no_votes")
    assert answer.synthesis == sf.RouterSynthesis(
        kind="vote", status="abstained", reason="no_votes"
    )


def test_the_answer_is_frozen_and_made_of_tuples() -> None:
    answer = _answered(decision())

    assert isinstance(answer, sf.RouterAnswer)
    assert isinstance(answer.evidence, sf.RouterScoreEvidence)
    assert isinstance(answer.evidence.scores, tuple)
    assert all(isinstance(pair, tuple) for pair in answer.selected)
    with pytest.raises(dataclasses.FrozenInstanceError):
        answer.answer = "changed"  # type: ignore[misc]


def test_one_capability_and_one_root_get_carry_the_call_and_nothing_registers_a_run() -> None:
    engine = Root((), httpx.Response(200, text=envelope(decision(), ANSWER)))

    answer = ask(engine, router(), "it's")

    assert isinstance(answer, sf.RouterAnswer)
    # INVARIANT: the run port raises on any Runs registration, so the log is the whole lifecycle.
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    (request,) = engine.root_requests
    assert request.url.path == "/"
    assert request.headers["URL4-Capability"] == TOKEN


def test_the_root_expression_is_the_inline_entry_with_the_question_document() -> None:
    engine = Root((), httpx.Response(200, text=envelope(decision(), ANSWER)))

    ask(engine, router(), "it's")

    root = url4.build(sent_q(engine))
    assert isinstance(root, url4.Expression)
    (source,) = root.sources
    assert isinstance(source, url4.RelExpr)
    assert source.path == "/ensemble/router/v1/answer"
    assert source.context is not None
    # WHY one quoted literal: url4 quoted text holds no control character, so the strict input
    # document travels as JSON text that both evaluations keep byte for byte.
    assert json.loads(unquote_text(source.context) or "") == {"input": "it's"}


def test_a_profile_name_still_answers_from_the_pilot_mount() -> None:
    result, requests = route(ok, QUESTION)

    # INVARIANT: a `str` keeps the pilot's one `GET /route-answer` and its `RoutedAnswer`.
    assert type(result) is RoutedAnswer
    (request,) = requests
    assert (request.method, request.url.path) == ("GET", "/route-answer")

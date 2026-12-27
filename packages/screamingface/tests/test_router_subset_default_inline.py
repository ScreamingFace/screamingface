"""Typed inline outcomes for the approved Model subset with an authored default."""

from __future__ import annotations

import json

import httpx
import pytest
from _inline_router_fixtures import MINT, QUESTION, ROOT, Root, ask
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document
from _router_envelopes import envelope, failure
from test_router_subset_default_metadata import GD, _gd
from test_router_subset_inline import _inline_block, _sent

import screamingface as sf

_ANSWERS = {
    "GD-selected": "written",
    "GD-default": "default-answer",
    "GD-default-empty": "default-answer",
}


def _engine(row: str) -> Root:
    expected = GD["inline"][row]
    record = json.loads(expected["record"])
    if "error" not in expected["result"]:
        body = envelope(record, _ANSWERS[row])
    else:
        error = expected["result"]["error"]
        body = envelope(
            record,
            None,
            fail=failure(record["failure"]["phase"], error["code"], billed=True),
        )
    ready = document(ROUTER_ID, "router-placement-v1")
    return Root((), httpx.Response(200, text=body), capabilities=(ready,))


@pytest.mark.parametrize("row", sorted(GD["inline"]))
def test_each_inline_default_outcome_sends_the_pinned_block_once(row: str) -> None:
    engine = _engine(row)

    outcome = ask(engine, _gd(), QUESTION)

    assert engine.log == [CAPABILITIES, MINT, ROOT]
    question, block = _sent(engine)
    assert question == {"input": QUESTION}
    assert block == _inline_block(GD["candidate"])
    if row == "GD-default-failed":
        assert isinstance(outcome, sf.RouterExecutionError)
    else:
        assert isinstance(outcome, sf.RouterAnswer)


def test_selected_default_subset_is_a_typed_synthesized_answer() -> None:
    outcome = ask(_engine("GD-selected"), _gd(), QUESTION)

    assert isinstance(outcome, sf.RouterAnswer)
    assert (outcome.status, outcome.answer, outcome.route) == ("answered", "written", "selected")
    assert outcome.selected == (
        ("code", "byom_0123456789abcdef0123456789abcdef/code"),
        ("math", "byom_0123456789abcdef0123456789abcdef/math"),
    )
    assert outcome.selected_model is None
    assert outcome.quorum == sf.RouterQuorum(floor=2, selected=2, answered=2)
    assert outcome.synthesis == sf.RouterSynthesis(kind="model", status="answered", reason=None)


@pytest.mark.parametrize(
    ("row", "reason", "parse", "unknown"),
    [
        ("GD-default", "unknown_only", "unrecognized", ("unknown",)),
        ("GD-default-empty", "empty", "unparsed", ()),
    ],
)
def test_default_answers_keep_unknown_and_empty_selection_distinct(
    row: str, reason: str, parse: str, unknown: tuple[str, ...]
) -> None:
    outcome = ask(_engine(row), _gd(), QUESTION)

    assert isinstance(outcome, sf.RouterAnswer)
    assert (outcome.status, outcome.answer, outcome.route) == (
        "answered",
        "default-answer",
        "default",
    )
    assert (outcome.selected, outcome.selected_model) == ((), None)
    assert isinstance(outcome.evidence, sf.RouterSelectorEvidence)
    assert (outcome.reason, outcome.evidence.parse, outcome.evidence.unknown) == (
        reason,
        parse,
        unknown,
    )
    assert (outcome.quorum, outcome.synthesis) == (None, None)


def test_a_failed_default_is_the_typed_default_phase_without_synthesis() -> None:
    outcome = ask(_engine("GD-default-failed"), _gd(), QUESTION)

    assert isinstance(outcome, sf.RouterExecutionError)
    assert (outcome.phase, outcome.code, outcome.may_have_billed) == (
        "default",
        "aigateway_http_403",
        True,
    )

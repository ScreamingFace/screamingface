# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A gateway judge that asks for structured output gets it, spelled as inspect spells it.

FEATURE (OME-1875 decision 11): Surge's GDP.pdf scorer calls its judge with
``GenerateConfig(response_schema=RESPONSE_SCHEMA)`` on every criterion, and retries only on a
reply it cannot parse. The Engine's gateway judge used to refuse the setting, so every GDP.pdf
Case would have failed as a scorer error. It now sends the schema as OpenAI's
``response_format``, the object inspect's own OpenAI provider sends, base64url-encoded into the
``response_format_b64`` param because url4's param grammar admits no JSON.

INVARIANTS the suite defends:

- the ``response_format`` the gateway body carries equals inspect's ``openai_completion_params``
  output for the same schema, byte for byte once serialized (``description``/``strict`` null);
- a judge call with no schema sends the very target it sent before (a recorded one), so other
  Benchmarks' gateway cache entries and pinned replays still match;
- every other grade-affecting setting is still refused by name.

Stand-ins: ``_RecordingFetch`` stands in for the node's model route and answers a fixed judge
reply, so no call leaves the process; ``_CachingGateway`` is that route plus the gateway's
exact-request cache; ``judge-4`` is a stand-in route name. Surge's scorer and
schema are the vendored ones. The gateway side (it accepts ``response_format`` for OpenRouter and
forwards it verbatim) is pinned by the aigateway's own tests, not re-run here.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.model import ChatMessageUser, GenerateConfig, ModelOutput, get_model  # noqa: E402
from inspect_ai.model._openai import openai_completion_params  # noqa: E402
from inspect_ai.scorer import Score, Target  # noqa: E402
from inspect_ai.solver import TaskState  # noqa: E402

from screamingface_engine.benchmarks.shared_grading.benchmark_aggregation import (  # noqa: E402
    CaseGradeOutcome,
    GradeRequest,
)
from screamingface_engine.benchmarks.shared_grading.payloads import TextPayload  # noqa: E402
from screamingface_engine.request_scope import (  # noqa: E402
    RequestScope,
    current_scope,
    request_scope,
)
from screamingface_engine.world.reply_origin import record_reply_origin  # noqa: E402
from screamingface_engine.world.request_parameters import model_params  # noqa: E402
from screamingface_engine_inspect.judge_provider import (  # noqa: E402
    JudgeTransport,
    bound_judge_transport,
)
from screamingface_engine_inspect.local_tasks.gdp_pdf import gdp_pdf as task_module  # noqa: E402
from screamingface_engine_inspect.local_tasks.gdp_pdf.vendor.scorer import (  # noqa: E402
    MAX_RETRIES,
    RESPONSE_SCHEMA,
)
from screamingface_engine_inspect.scorer_adapter import inspect_grade_case  # noqa: E402
from url4.wire.subrequest import extract_expression_params  # noqa: E402

#: The judge's reply in Surge's schema: criterion met.
_MET: str = '{"rationale": "States 7.2%.", "score": "1"}'

#: A judge call with no schema, recorded on PR 3 (c8b6c1601) before this change: pins
#: temperature=0 and max_tokens=2048, one user message with url4-escaped characters in it.
_RECORDED_TARGET: str = (
    '/judge-4?temperature=0&max_tokens=2048&q=(%7B"schema":"screamingface.candidate-input.v1",'
    '"messages":[%7B"role":"user","content":"Grade%20this:%20Paris%20%26%20%28France%29"%7D]%7D)'
)


class _RecordingFetch:
    """A fake node fetch: records every target, answers with a fixed judge reply."""

    def __init__(self, reply: str = _MET) -> None:
        self.targets: list[str] = []
        self.reply: str = reply

    async def __call__(self, target: str) -> str:
        self.targets.append(target)
        return self.reply


def _gateway_body_fields(target: str) -> dict[str, object]:
    """The chat body fields one recorded judge call becomes: the node's url4 decoder (which
    enforces the param grammar), then the connector's own projection into the body."""

    params, _ = extract_expression_params(target.partition("?")[2])
    return model_params(params)


def _inspects_response_format() -> dict[str, Any]:
    """What inspect's OpenAI chat-completions provider sends for Surge's schema
    (``openai_completions.py`` calls ``openai_completion_params`` with no ``schema_exclude``)."""

    params: dict[str, Any] = openai_completion_params(
        "any-model", GenerateConfig(response_schema=RESPONSE_SCHEMA), tools=False
    )
    return params["response_format"]


async def _generate(transport: JudgeTransport, config: GenerateConfig, prompt: str) -> str:
    """One judge call through the gateway judge provider; returns the completion."""

    model = get_model("screamingface/judge-4", memoize=False)
    with bound_judge_transport(transport):
        output: ModelOutput = await model.generate([ChatMessageUser(content=prompt)], config=config)
    return output.completion


def test_surges_schema_reaches_the_gateway_body_as_inspects_response_format() -> None:
    fetch: _RecordingFetch = _RecordingFetch()
    transport: JudgeTransport = JudgeTransport(fetch=fetch, params=(("temperature", "0"),))

    completion: str = asyncio.run(
        _generate(transport, GenerateConfig(response_schema=RESPONSE_SCHEMA), "grade this")
    )

    assert completion == _MET
    body: dict[str, object] = _gateway_body_fields(fetch.targets[0])
    # WHY compared as serialized JSON too: dict equality would let a key order or a dropped
    # null slip; the gateway forwards these bytes (description and strict as null) verbatim.
    assert body["response_format"] == _inspects_response_format()
    assert json.dumps(body["response_format"]) == json.dumps(_inspects_response_format())
    assert body["temperature"] == 0
    # The pins stay first and the schema rides last, so a pinned call's prefix is unchanged.
    assert fetch.targets[0].startswith("/judge-4?temperature=0&response_format_b64=")


def test_a_judge_call_without_a_schema_sends_the_recorded_request_unchanged() -> None:
    fetch: _RecordingFetch = _RecordingFetch(reply="GRADE: C")
    transport: JudgeTransport = JudgeTransport(
        fetch=fetch, params=(("temperature", "0"), ("max_tokens", "2048"))
    )

    asyncio.run(_generate(transport, GenerateConfig(), "Grade this: Paris & (France)"))

    assert fetch.targets == [_RECORDED_TARGET]
    assert "response_format" not in _gateway_body_fields(fetch.targets[0])


def test_a_schema_does_not_admit_any_other_setting_the_wire_would_drop() -> None:
    fetch: _RecordingFetch = _RecordingFetch()
    config: GenerateConfig = GenerateConfig(
        response_schema=RESPONSE_SCHEMA, reasoning_effort="high"
    )

    with pytest.raises(RuntimeError, match=r"\['reasoning_effort'\]"):
        asyncio.run(_generate(JudgeTransport(fetch=fetch), config, "grade this"))
    assert fetch.targets == []


def test_surges_scorer_grades_through_the_gateway_judge_with_its_schema_on_every_call() -> None:
    """The end-to-end proof: Surge's own GDP.pdf scorer, its judge resolved to the gateway
    judge provider. Before this change each criterion's call raised, and Surge's scorer catches
    only its ParseError, so the Case failed as a scorer error."""

    fetch: _RecordingFetch = _RecordingFetch()
    criteria: list[str] = ["States the CAGR as 7.2%", "Names the services segment"]
    state: TaskState = TaskState(
        model="screamingface/candidate",  # type: ignore[arg-type]
        sample_id=1,
        epoch=1,
        input="unused",
        messages=[],
        output=ModelOutput.from_content("screamingface/candidate", "7.2%, from services."),
    )

    async def grade() -> Score | None:
        with bound_judge_transport(JudgeTransport(fetch=fetch, params=(("temperature", "0"),))):
            return await task_module.gdp_pdf_rubric("screamingface/judge-4")(
                state, Target(criteria)
            )

    score: Score | None = asyncio.run(grade())

    assert score is not None
    assert score.value == {"all_pass": 1.0, "mean_criteria": 1.0}
    # One judge call per criterion, each carrying the schema.
    assert len(fetch.targets) == len(criteria)
    assert all(
        _gateway_body_fields(target)["response_format"] == _inspects_response_format()
        for target in fetch.targets
    )


def test_a_pass_seeded_judge_call_still_carries_the_schema() -> None:
    # WHY: a row with ``seed_per_pass`` builds its allowed settings on its own branch; dropping
    # the carried fields there would refuse Surge's schema on exactly those rows.
    fetch: _RecordingFetch = _RecordingFetch()
    transport: JudgeTransport = JudgeTransport(
        fetch=fetch, params=(("temperature", "0"),), seed_per_pass=True
    )

    asyncio.run(
        _generate(transport, GenerateConfig(seed=2, response_schema=RESPONSE_SCHEMA), "grade this")
    )

    body: dict[str, object] = _gateway_body_fields(fetch.targets[0])
    assert body["seed"] == 2
    assert body["response_format"] == _inspects_response_format()


# ── Surge's 5 tries per criterion: same bytes, so the row must ask for redraws ─────────────

#: A judge reply Surge's parser refuses, so its scorer asks again.
_NOT_JSON: str = "not json"

#: Surge's tries per criterion: the first ask plus ``MAX_RETRIES`` more.
_SURGE_TRIES: int = MAX_RETRIES + 1


class _CachingGateway:
    """A stand-in route plus exact-request cache whose judge never answers in form: a request
    is answered live, a repeat of the same bytes from the store unless the scope opts out of
    the cache, and each reply's origin is recorded as the connector records it."""

    def __init__(self) -> None:
        self.stored: set[str] = set()
        self.cache_skipped: list[bool] = []
        self.live_draws: int = 0

    async def __call__(self, target: str) -> str:
        skip: bool = current_scope().cache.participate is False
        self.cache_skipped.append(skip)
        if target in self.stored and not skip:
            record_reply_origin("cache")
            return _NOT_JSON
        record_reply_origin("live")
        self.live_draws += 1
        self.stored.add(target)
        return _NOT_JSON


def _answered_state() -> TaskState:
    """A Candidate's finished answer, as Surge's scorer reads it."""

    return TaskState(
        model="screamingface/candidate",  # type: ignore[arg-type]
        sample_id=1,
        epoch=1,
        input="unused",
        messages=[],
        output=ModelOutput.from_content("screamingface/candidate", "7.2%, from services."),
    )


async def _surge_grades_one_criterion(gateway: _CachingGateway, redraw_repeats: bool) -> Score:
    """Surge's scorer on one criterion, its judge the gateway judge on ``gateway``."""

    transport: JudgeTransport = JudgeTransport(
        fetch=gateway, params=(("temperature", "0"),), redraw_repeats=redraw_repeats
    )
    with request_scope(RequestScope(origin="run")), bound_judge_transport(transport):
        score: Score | None = await task_module.gdp_pdf_rubric("screamingface/judge-4")(
            _answered_state(), Target(["States the CAGR as 7.2%"])
        )
    assert score is not None
    return score


@pytest.mark.asyncio
async def test_surges_re_asks_are_new_draws_on_a_row_that_declares_redraws() -> None:
    """Surge's 5 tries send the same bytes. On a row with ``redraw_repeats`` tries 2 to 5 opt
    out of the gateway cache, so each is a real draw from the judge, as in Surge's harness."""

    gateway: _CachingGateway = _CachingGateway()

    await _surge_grades_one_criterion(gateway, redraw_repeats=True)

    assert gateway.cache_skipped == [False, True, True, True, True]
    assert gateway.live_draws == _SURGE_TRIES


@pytest.mark.asyncio
async def test_without_redraws_surges_five_tries_are_one_draw_read_five_times() -> None:
    """WHY the GDP.pdf row must set ``redraw_repeats``: without it the cache answers tries 2 to
    5 with try 1's unparseable reply, so the criterion goes unscored after one real draw."""

    gateway: _CachingGateway = _CachingGateway()

    await _surge_grades_one_criterion(gateway, redraw_repeats=False)

    assert gateway.cache_skipped == [False] * _SURGE_TRIES
    assert gateway.live_draws == 1


# ── a blank judge reply: named for the judge ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_blank_judge_reply_fails_surges_case_as_judge_reply_invalid() -> None:
    """Surge's parser would count a blank reply as unparseable and ask again. The gateway judge
    refuses a blank before Surge's scorer sees it, and Surge catches only its own ParseError,
    so the Case fails on the first blank: one call for the criterion, not five. The failure is
    named for the judge (``judge_reply_invalid``), the code the SDK's re-grade accepts."""

    fetch: _RecordingFetch = _RecordingFetch(reply="   ")
    grade = inspect_grade_case(
        task_module.gdp_pdf_rubric("screamingface/judge-4"),
        named_scores=("all_pass", "mean_criteria"),
        nan_headline_is_unparsed_judge=True,
    )
    request: GradeRequest = GradeRequest(
        case_id=3,
        input=TextPayload(text="What was the CAGR?"),
        answer=TextPayload(text="7.2%, from services."),
        row={"case": {"status": "answered"}},
        material={"target": ["States the CAGR as 7.2%"]},
    )

    with bound_judge_transport(JudgeTransport(fetch=fetch, params=(("temperature", "0"),))):
        outcome: CaseGradeOutcome = await grade(request)

    assert outcome.failure_code == "judge_reply_invalid"
    assert outcome.score is None
    assert len(fetch.targets) == 1

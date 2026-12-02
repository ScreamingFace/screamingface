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
reply, so no call leaves the process; ``judge-4`` is a stand-in route name. Surge's scorer and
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

from screamingface_engine.world.request_parameters import model_params  # noqa: E402
from screamingface_engine_inspect.judge_provider import (  # noqa: E402
    JudgeTransport,
    bound_judge_transport,
)
from screamingface_engine_inspect.local_tasks.gdp_pdf import gdp_pdf as task_module  # noqa: E402
from screamingface_engine_inspect.local_tasks.gdp_pdf.vendor.scorer import (  # noqa: E402
    RESPONSE_SCHEMA,
)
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

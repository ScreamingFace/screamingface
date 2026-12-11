"""A benchmark Candidate that reads a SyftHub source: the judge call does not use the cache.

FEATURE: SyftHub route, plan unit U8, tests SB-1 to SB-13, SB-18 and SB-19
(spec docs/spec/2026-12-03-syfthub-search-route.md, D16.3, D16.6, D17.3, owner decision A10).

WHY (spec D16.6, plan PD31): a Benchmark grades each Case with a judge model call that reads
the Candidate Invocation. When the Candidate read a private source, its answer can repeat the
documents, so the judge call can hold source text too. The request cache of aigateway has no
caller in its key, so that call must not use it. The label of url4 must carry the route from
the nested run of the Candidate adapter to the judge step. SB-1 proves it on the real path of a
Benchmark run (`_syfthub_benchmark.run_benchmark`). SB-2 is the control: with no source, the
judge keeps the cache policy of the run.

SB-3 to SB-13 run each other compiled form of a Candidate with a source (spec D16.3) through
the same path: a block, a block with `sf.Concat`, a panel with a quorum, a pipeline whose query a
model writes, the context form with text and with a picture, one source that two models read,
the query view of `$input`, a failed source call, and the cost summary.

SB-18 and SB-19 (plan U13, spec D17.3) run the form of a query model: a model writes the query
of the source from the input of its step, and the next model reads the documents with the
context form. SB-19 is the query model that fails or gives blank text.

The Candidate expressions are the forms that the client compiles (plan PD34, PD37), written as
text. Offline throughout: `FakeHub` and a mock aigateway.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from _syfthub_benchmark import (
    ANSWER_WORD,
    CALL_PRICE_USD,
    JUDGE_WORD,
    OFF,
    SOURCE_PIPELINE,
    TOKEN,
    fake_hub,
    hub_queries,
    run_benchmark,
)
from syfthub.testing import FakeHub

from screamingface_engine.benchmarks.contract import (
    CANDIDATE_INPUT_SCHEMA,
    CANDIDATE_INPUT_V2_SCHEMA,
)
from screamingface_engine.world.accounting import PRICING_VERSION
from url4.core.parser import build
from url4.streaming.interfaces import Completed
from url4.streaming.protocol import CachePolicy

# The forms below are the compiled text of PD34 and PD37 as written there: each parses as it is
# (`test_each_candidate_form_parses`), so no quoting was changed.

#: Pipeline form (PD34): the source step, then a model that reads its documents.
PIPELINE = SOURCE_PIPELINE
#: Context form (PD37): the model gets the Fusion object with the Case input and the documents.
CONTEXT = (
    "(source_1:0.0:/syfthub(alice/notes)!'$input';limit=5, "
    f"model_1:0.0:/m({{input: '$input', outputs: {{member_1: '$source_1'}}}})!'{ANSWER_WORD}')"
    "!'$model_1'"
)
#: No source: one model answers the Case.
PLAIN = f"(model_1:0.0:/m($input)!'{ANSWER_WORD}')!'$model_1'"


@pytest.mark.parametrize(
    "expression", [PIPELINE, CONTEXT, PLAIN], ids=["pipeline", "context", "plain"]
)
def test_each_candidate_form_parses(expression: str) -> None:
    """The forms of PD34 and PD37 are valid url4, as written."""
    build(expression)


# --- SB-1: the judge of an answer made from source text ------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("form", [PIPELINE, CONTEXT], ids=["pipeline", "context"])
@pytest.mark.parametrize("stated", [None, True, False])
async def test_the_judge_call_that_reads_an_answer_made_from_source_text_does_not_use_the_cache(
    form: str, stated: bool | None
) -> None:
    """SB-1: the answer step and the judge step are off when the run says nothing, yes, or no."""
    run = await run_benchmark(form, cache=CachePolicy(participate=stated))

    assert run.error is None, run.error.code if run.error is not None else None
    answer = run.gateway.body_with(ANSWER_WORD)
    assert "Doc text" in json.dumps(answer["messages"])
    assert answer.get("cache") == OFF
    assert run.gateway.body_with(JUDGE_WORD).get("cache") == OFF
    assert len(hub_queries(run.hub)) == 1
    # WHY a bool and not `TOKEN not in ...`: a failed assert must not print the token.
    leaked = TOKEN in json.dumps(run.gateway.bodies)
    assert not leaked


# --- SB-2: the control -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stated", [None, True])
async def test_with_a_candidate_that_has_no_source_the_judge_keeps_the_runs_policy(
    stated: bool | None,
) -> None:
    """SB-2: with no source in the Candidate, no call of the Case has a `cache` field."""
    run = await run_benchmark(PLAIN, cache=CachePolicy(participate=stated))

    assert run.error is None, run.error.code if run.error is not None else None
    assert "cache" not in run.gateway.body_with(ANSWER_WORD)
    assert "cache" not in run.gateway.body_with(JUDGE_WORD)
    assert hub_queries(run.hub) == []


# --- SB-3 to SB-13: each other compiled form of a Candidate with a source --------------------
#
# The forms below are the text that the client compiler writes for MODEL members
# (`packages/screamingface/src/screamingface/_evaluation/candidate.py`, run on 2026-12-08 for
# `sf.Fanout([...]) >> sf.Synthesize(...)`, `... >> sf.Concat() >> sf.Synthesize(...)`,
# `sf.Fanout([sf.Model(..., optional=True), ...], quorum=1) >> sf.Synthesize(...)` and
# `sf.Pipeline([...])`), with one member replaced by the source call of PD34. Two changes, the
# same in each form: the model route is `/m` (the one model of the test world), and each prompt
# is a word, so that a test finds its call. The `_sf_recipe` metadata binding is left out: the
# Engine does not read it (spec F25).

#: The source call of PD34 that reads the Case input.
_SOURCE = "source_1:0.0:/syfthub(alice/notes)!'$input';limit=5"
#: The word in the intent of a member model beside the source, and its answer.
MEMBER_WORD = "member-word"
MEMBER_ANSWER = "member answer"
#: The word in the intent of a model that writes the query of the source (SB-7), and its answer.
QUERY_WORD = "query-word"
QUERY_ANSWER = "notes about the launch"
#: The word in the intent of the second model that reads the same source (SB-10).
SECOND_WORD = "second-word"
#: The documents text of the one document of `fake_hub`, as the route formats it.
DOCUMENTS = "[1] (alice/notes) Doc\nDoc text"

_MEMBER = f"model_1:0.0:/m($input)!'{MEMBER_WORD}'"
_BLOCK_OUTPUTS = "{input: '$input', outputs: {member_1: '$source_1', member_2: '$model_1'}}"

#: Block form (D16.3): the source and a model are members; the writer gets `{input, outputs}`.
BLOCK = (
    f"({_SOURCE}, {_MEMBER}, synthesis_1:0.0:/m({_BLOCK_OUTPUTS})!'{ANSWER_WORD}')!'$synthesis_1'"
)
# WHY a raw string: the separator is written as JSON (`\n`), and the url4 escape doubles each
# backslash, so the text has two backslashes before each `n`, as the compiler writes it.
_CONCAT_SPEC = (
    r'{"extract":null,"members":["member_1","member_2"],"normalize":null,'
    r'"reduce":{"args":{"label":true,"separator":"\\n\\n---\\n\\n"},"op":"join@1"},'
    r'"reducer":"concat","schema":"screamingface.combine-spec.v1",'
    r'"select":{"args":{},"op":"all@1"},"weights":null}'
)
#: Block form with `sf.Concat`: the combine route joins the members, then the writer reads it.
CONCAT = (
    f"({_SOURCE}, {_MEMBER}, "
    f"synthesis_1:0.0:/ensemble/combine/v1?binding=synthesis_1&q=({_BLOCK_OUTPUTS})"
    f"!'{_CONCAT_SPEC}', "
    f"model_2:0.0:/m($synthesis_1)!'{ANSWER_WORD}')!'$model_2'"
)
#: Panel form: the source is an optional member, the model a required one, and a quorum of one.
PANEL = (
    f"(panel_1:0.0:(member_1:1.0:({_SOURCE})!'$source_1';optional, "
    f"member_2:1.0:({_MEMBER})!'$model_1';required)!'';quorum=1, "
    f"synthesis_1:0.0:/m({{input: '$input', outputs: '$panel_1'}})!'{ANSWER_WORD}')"
    "!'$synthesis_1'"
)
#: Pipeline form whose query a model writes: model, then source, then a model on the documents.
QUERY_PIPELINE = (
    f"(model_1:0.0:/m($input)!'{QUERY_WORD}', "
    "source_1:0.0:/syfthub(alice/notes)!'$model_1';limit=5, "
    f"model_2:0.0:/m($source_1)!'{ANSWER_WORD}')!'$model_2'"
)
_CONTEXT_OUTPUTS = "{input: '$input', outputs: {member_1: '$source_1'}}"
#: Query model form (plan U13, spec D17.3): a model writes the query from the input of its step,
#: the source reads it, and the next model gets the documents with the context form.
QUERY_CONTEXT = (
    f"(model_1:0.0:/m($input)!'{QUERY_WORD}', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', "
    f"model_2:0.0:/m({{input: '$input', outputs: {{member_1: '$source_1'}}}})!'{ANSWER_WORD}')"
    "!'$model_2'"
)
#: The documents text of the one document of the source `nasa/news`, as the route formats it.
NASA_DOCUMENTS = "[1] (nasa/news) Doc\nDoc text"
#: One named source that two models read with the context form (PD35), then a writer.
TWO_READERS = (
    f"({_SOURCE}, "
    f"model_1:0.0:/m({_CONTEXT_OUTPUTS})!'{MEMBER_WORD}', "
    f"model_2:0.0:/m({_CONTEXT_OUTPUTS})!'{SECOND_WORD}', "
    "synthesis_1:0.0:/m({input: '$input', outputs: {member_1: '$model_1', member_2: '$model_2'}})"
    f"!'{ANSWER_WORD}')!'$synthesis_1'"
)

_REPLIES = {MEMBER_WORD: MEMBER_ANSWER, QUERY_WORD: QUERY_ANSWER}
#: A PNG data URI the envelope reader accepts (the example of `benchmarks/candidate_input.py`).
_PNG = "data:image/png;base64,iVBORw0KGgo="
_PICTURE_QUESTION = "What is in the picture?"
#: A Case with a picture: the v2 envelope, one question and one picture.
PICTURE_CASE = json.dumps(
    {
        "schema": CANDIDATE_INPUT_V2_SCHEMA,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _PICTURE_QUESTION},
                    {"type": "image_url", "image_url": {"url": _PNG}},
                ],
            }
        ],
    }
)
#: A Case that is a v1 envelope: a conversation of text messages; the last user one is the query.
CONVERSATION_CASE = json.dumps(
    {
        "schema": CANDIDATE_INPUT_SCHEMA,
        "messages": [
            {"role": "user", "content": "an earlier question"},
            {"role": "assistant", "content": "an earlier answer"},
            {"role": "user", "content": "the last question"},
        ],
    }
)


def _user_object(body: dict[str, Any]) -> Any:
    """The JSON object that a text Case gives as the user message of a model call."""
    messages: list[dict[str, Any]] = body["messages"]
    assert messages[-1]["role"] == "user"
    return json.loads(messages[-1]["content"])


def _answered(row: Any) -> bool:
    """True when a Case row has a Candidate Invocation that completed."""
    if not isinstance(row, dict) or "candidate_invocation" not in row:
        return False
    invocation: Any = json.loads(row["candidate_invocation"])  # pyright: ignore[reportUnknownArgumentType]
    return isinstance(invocation, dict) and invocation.get("status") == "completed"  # pyright: ignore[reportUnknownMemberType]


@pytest.mark.parametrize(
    "expression",
    [BLOCK, CONCAT, PANEL, QUERY_PIPELINE, TWO_READERS, QUERY_CONTEXT],
    ids=["block", "concat", "panel", "query-pipeline", "two-readers", "query-context"],
)
def test_each_other_candidate_form_parses(expression: str) -> None:
    """The forms of SB-3 to SB-13, SB-18 and SB-19 are valid url4, as written."""
    build(expression)


# --- SB-3: the block form ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_writer_of_a_block_gets_the_documents_in_the_slot_of_the_source() -> None:
    """SB-3: the writer gets `{input, outputs}`, with each member's text in its own slot."""
    run = await run_benchmark(BLOCK, replies=_REPLIES)

    assert run.error is None, run.error.code if run.error is not None else None
    fusion = _user_object(run.gateway.body_with(ANSWER_WORD))
    assert fusion["input"] == "what happened"
    assert fusion["outputs"]["member_1"] == DOCUMENTS
    assert fusion["outputs"]["member_2"] == MEMBER_ANSWER
    assert len(hub_queries(run.hub)) == 1
    assert _answered(run.rows()[0])


# --- SB-4: the cache policy of each call of the block --------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stated", [None, True])
async def test_each_call_after_the_source_is_off_and_the_member_beside_it_keeps_the_policy(
    stated: bool | None,
) -> None:
    """SB-4: the writer and the judge read source text, so they are off; the member model beside
    the source does not read it, so it keeps the policy of the run (no `cache` field)."""
    run = await run_benchmark(BLOCK, cache=CachePolicy(participate=stated), replies=_REPLIES)

    assert run.error is None, run.error.code if run.error is not None else None
    member = run.gateway.body_with(MEMBER_WORD)
    assert "cache" not in member
    later = [body for body in run.gateway.bodies if body is not member]
    assert len(later) == 2  # the writer and the judge
    assert [body.get("cache") for body in later] == [OFF, OFF]
    assert run.gateway.body_with(ANSWER_WORD).get("cache") == OFF
    assert run.gateway.body_with(JUDGE_WORD).get("cache") == OFF


# --- SB-5: the block form with sf.Concat ---------------------------------------------------------


@pytest.mark.asyncio
async def test_a_concat_block_with_a_source_member_gives_the_writer_the_joined_text() -> None:
    """SB-5: the combine route joins the documents and the member answer; the writer reads it.

    WHY a failure here is an owner decision and not a test change (plan PD31): the combine route
    was made for model members. If it refuses a source member, the run stops for the owner.
    """
    run = await run_benchmark(CONCAT, replies=_REPLIES)

    assert run.error is None, run.error.code if run.error is not None else None
    rows = run.rows()
    assert _answered(rows[0]), rows[0]
    writer = run.gateway.body_with(ANSWER_WORD)
    joined: str = writer["messages"][-1]["content"]
    assert "Doc text" in joined
    assert MEMBER_ANSWER in joined
    assert writer.get("cache") == OFF


# --- SB-6: the panel form with an optional source and a quorum -----------------------------------


def _refusing_space() -> FakeHub:
    hub = fake_hub()
    hub.space("alice").reject("notes")
    return hub


def _failing_space() -> FakeHub:
    hub = fake_hub()
    hub.space("alice").reject("notes", status=500, outcome="error")
    return hub


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "make_hub", [_refusing_space, _failing_space], ids=["space-refuses", "space-fails"]
)
async def test_an_optional_source_that_fails_is_left_out_and_the_quorum_gives_an_answer(
    make_hub: Callable[[], FakeHub],
) -> None:
    """SB-6: the failed source member is dropped; one member meets `quorum=1`; the Case answers."""
    hub = make_hub()
    run = await run_benchmark(PANEL, hub=hub, replies=_REPLIES)

    assert run.error is None, run.error.code if run.error is not None else None
    rows = run.rows()
    assert _answered(rows[0]), rows[0]
    assert hub_queries(hub)  # the source was called, and it failed
    writer = run.gateway.body_with(ANSWER_WORD)
    outputs = json.dumps(writer["messages"])
    assert MEMBER_ANSWER in outputs
    assert "Doc text" not in outputs


# --- SB-7: the pipeline form whose query a model writes ------------------------------------------


@pytest.mark.asyncio
async def test_a_model_writes_the_query_and_the_next_model_gets_the_documents() -> None:
    """SB-7: the Hub gets the answer of `model_1` as the query; `model_2` reads the documents."""
    run = await run_benchmark(QUERY_PIPELINE, replies=_REPLIES)

    assert run.error is None, run.error.code if run.error is not None else None
    assert [query["messages"] for query in hub_queries(run.hub)] == [QUERY_ANSWER]
    answer = run.gateway.body_with(ANSWER_WORD)
    assert answer["messages"][-1]["content"] == DOCUMENTS
    assert answer.get("cache") == OFF
    # The query model reads only the Case: it comes before the source.
    assert "cache" not in run.gateway.body_with(QUERY_WORD)


# --- SB-8 and SB-9: the context form -------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_context_form_gives_a_model_its_prompt_and_the_object_with_the_documents() -> (
    None
):
    """SB-8: a text Case; the model is not a writer. It gets its own system prompt, and the
    Fusion object with the Case input and the documents as its user message."""
    run = await run_benchmark(CONTEXT)

    assert run.error is None, run.error.code if run.error is not None else None
    body = run.gateway.body_with(ANSWER_WORD)
    assert body["messages"][0] == {"role": "system", "content": ANSWER_WORD}
    fusion = _user_object(body)
    assert fusion == {"input": "what happened", "outputs": {"member_1": DOCUMENTS}}


@pytest.mark.asyncio
async def test_the_context_form_with_a_picture_gives_the_picture_to_the_model_not_the_hub() -> None:
    """SB-9 (PD28): the model gets the picture part and the text; the Hub gets the last user text
    of the Case, and no picture."""
    run = await run_benchmark(CONTEXT, case_inputs=[PICTURE_CASE])

    assert run.error is None, run.error.code if run.error is not None else None
    assert _answered(run.rows()[0]), run.rows()[0]
    body = run.gateway.body_with(ANSWER_WORD)
    parts: list[dict[str, Any]] = body["messages"][-1]["content"]
    assert [part["type"] for part in parts] == ["image_url", "text"]
    # WHY a stored file: the connector uploads each picture of a Case and names it in the call.
    assert parts[0]["image_url"]["url"].startswith("blob:sha256/")
    assert len(run.gateway.uploads) == 1
    assert _PICTURE_QUESTION in parts[1]["text"]
    assert "Doc text" in parts[1]["text"]
    queries = hub_queries(run.hub)
    assert [query["messages"] for query in queries] == [_PICTURE_QUESTION]
    sent = json.dumps(queries)
    assert "data:" not in sent
    assert "base64" not in sent


# --- SB-10: one named source that two models read -------------------------------------------------


@pytest.mark.asyncio
async def test_one_named_source_that_two_models_read_is_one_hub_call_for_each_case() -> None:
    """SB-10 (PD35, F26): the source runs one time for each Case, and both models get its text."""
    run = await run_benchmark(TWO_READERS, case_inputs=("first case", "second case"))

    assert run.error is None, run.error.code if run.error is not None else None
    assert sorted(query["messages"] for query in hub_queries(run.hub)) == [
        "first case",
        "second case",
    ]
    for word in (MEMBER_WORD, SECOND_WORD):
        readers = run.gateway.bodies_with(word)
        assert len(readers) == 2  # one for each Case
        assert all("Doc text" in json.dumps(body["messages"]) for body in readers)


# --- SB-11: '$input' as the query ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case_input", "query"),
    [("what happened", "what happened"), (CONVERSATION_CASE, "the last question")],
    ids=["text-case", "v1-envelope-case"],
)
async def test_input_as_the_query_gives_the_case_text_or_the_last_user_message(
    case_input: str, query: str
) -> None:
    """SB-11 (PD28): a text Case is the query as it is; an envelope gives its last user message."""
    run = await run_benchmark(PIPELINE, case_inputs=[case_input])

    assert run.error is None, run.error.code if run.error is not None else None
    assert [sent["messages"] for sent in hub_queries(run.hub)] == [query]


# --- SB-12: a source call that fails for one Case ------------------------------------------------

_MARK = "refuse-this-case"


@pytest.mark.asyncio
async def test_a_source_that_is_unavailable_for_one_case_is_an_error_row_and_the_run_goes_on() -> (
    None
):
    """SB-12 (PD29): `syfthub_source_unavailable` is an error row of its Case, not a run stop."""
    answering = fake_hub()
    refusing = fake_hub(reject=[("alice", "notes")])

    def hub_handler(request: httpx.Request) -> httpx.Response:
        # The Space refuses only the query of the first Case.
        if request.url.path.endswith("/query") and _MARK.encode() in request.content:
            return refusing.handle(request)
        return answering.handle(request)

    run = await run_benchmark(
        PIPELINE,
        case_inputs=(f"first case {_MARK}", "second case"),
        hub=answering,
        hub_handler=hub_handler,
    )

    assert run.error is None, run.error.code if run.error is not None else None
    first, second = run.rows()
    assert first["error"]["code"] == "syfthub_source_unavailable"
    assert first["error"]["retryable"] is False
    assert _answered(second), second
    assert [query["messages"] for query in hub_queries(refusing)] == [f"first case {_MARK}"]
    assert [query["messages"] for query in hub_queries(answering)] == ["second case"]
    assert run.summary is not None
    assert run.summary.outcome == "succeeded"
    leaked = TOKEN in json.dumps(run.rows())
    assert not leaked


# --- SB-13: the cost summary of a run with a source member ---------------------------------------


@pytest.mark.asyncio
async def test_the_cost_summary_of_a_run_with_a_source_member_stays_complete() -> None:
    """SB-13 (spec D11): the route records no cost, so a run whose model calls are all priced
    keeps a priced total. A cost of the route that is not known would make the total unpriced.
    """
    run = await run_benchmark(BLOCK, replies=_REPLIES, priced=True)

    assert run.error is None, run.error.code if run.error is not None else None
    assert len(hub_queries(run.hub)) == 1
    calls = len(run.gateway.bodies)
    assert calls == 3  # the member, the writer and the judge
    expected = Decimal(CALL_PRICE_USD) * calls
    (completed,) = [step for step in run.steps if isinstance(step, Completed)]
    assert completed.subtree_cost.pricing_version == PRICING_VERSION
    assert completed.subtree_cost.cost.total_usd == expected
    assert run.summary is not None
    assert (run.summary.pricing_version, run.summary.cost_usd) == (PRICING_VERSION, expected)


# --- SB-18: a query model in context= (spec D17.3) ------------------------------------------------


@pytest.mark.asyncio
async def test_a_query_model_in_context_gives_the_hub_its_answer_and_only_the_reader_is_off() -> (
    None
):
    """SB-18: the Hub gets the answer of `model_1` as the query. `model_2` gets the Fusion object
    with the Case input and the documents, with the cache off; so does the judge."""
    run = await run_benchmark(
        QUERY_CONTEXT, hub=fake_hub(configured=("nasa", "news")), replies=_REPLIES
    )

    assert run.error is None, run.error.code if run.error is not None else None
    assert [query["messages"] for query in hub_queries(run.hub)] == [QUERY_ANSWER]
    # WHY no `cache` field: the input of the query model does not derive from the route (D14),
    # so it keeps the shared cache, as in SB-7.
    assert "cache" not in run.gateway.body_with(QUERY_WORD)
    answer = run.gateway.body_with(ANSWER_WORD)
    assert answer.get("cache") == OFF
    assert _user_object(answer) == {
        "input": "what happened",
        "outputs": {"member_1": NASA_DOCUMENTS},
    }
    assert run.gateway.body_with(JUDGE_WORD).get("cache") == OFF
    leaked = TOKEN in json.dumps(run.gateway.bodies)
    assert not leaked


# --- SB-19: a query model that fails or gives blank text -----------------------------------------


@pytest.mark.asyncio
async def test_a_query_model_that_fails_calls_no_route_and_the_case_is_an_error() -> None:
    """SB-19 (a): the gateway refuses the call of the query model, so the source is not called,
    the answer model is not called, and the Case is an error."""
    # WHY 400: the gateway transport reads each 4xx as permanent, so the call is not retried.
    run = await run_benchmark(
        QUERY_CONTEXT, hub=fake_hub(configured=("nasa", "news")), refusals={QUERY_WORD: 400}
    )

    assert hub_queries(run.hub) == []
    assert run.gateway.bodies_with(ANSWER_WORD) == []
    # One call only: the refusal is not retried, and a Case with no answer gets no judge call.
    assert len(run.gateway.bodies) == 1
    # The Case is an error row; the run is not stopped.
    assert run.error is None, run.error.code if run.error is not None else None
    (row,) = run.rows()
    assert not _answered(row), row
    assert row["error"]["code"] == "aigateway_http_400", row
    assert row["error"]["retryable"] is False
    assert run.summary is not None
    assert run.summary.outcome == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "spaces"])
async def test_a_query_model_that_gives_blank_text_gives_the_case_the_code_request_invalid(
    blank: str,
) -> None:
    """SB-19 (b): blank text is not a query. The route refuses it before a Hub call, and the
    Case has the code `syfthub_request_invalid`."""
    run = await run_benchmark(
        QUERY_CONTEXT, hub=fake_hub(configured=("nasa", "news")), replies={QUERY_WORD: blank}
    )

    assert run.error is None, run.error.code if run.error is not None else None
    # The route refuses the blank query before it asks the Hub or the Space anything.
    assert run.hub.calls == []
    (row,) = run.rows()
    assert row["error"]["code"] == "syfthub_request_invalid", row
    assert row["error"]["retryable"] is False
    assert len(run.gateway.bodies) == 1  # the query model only: no answer and no judge call

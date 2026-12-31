# pyright: reportMissingImports=false
# WHY file-level: the local Task imports inspect_ai, absent in the extra-less typecheck install.
"""PrivateBench News, asked without the articles, as a LOCAL inspect Task.

What these tests pin, and why:

- the Candidate's prompt: the instruction of the harness that wrote the dataset, then the
  question alone or with its options; the reference answer, the article's title and its
  URL are never in it;
- the rows: each of the eight item types goes to one of two judges, and a damaged row is
  refused, never graded against a guess;
- the Judge's prompts: the source harness's bytes (pinned by hash), with the expected
  answer on an answer item and what the archive says on a control item;
- the verdicts: correct, abstain or hallucinate, and the score each one earns per item
  type; anything unreadable is no verdict, so the redraw helper asks again;
- the loader: a repeated row id is refused, and the pinned sha256 is the inspected file's;
- grading through the row's real per-Case hook: the score, a judge that never gives a
  verdict failing the Case by name, and the judge call's messages and pinned params;
- the rows: `privatebench_news`, origin `screamingface`, the house judge pinned, 69 Cases.

Runs only with the `inspect` extra installed.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qsl

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.dataset import Sample  # noqa: E402

from screamingface_engine.benchmarks.provenance import provenance_gaps  # noqa: E402
from screamingface_engine.benchmarks.shared_grading.benchmark_aggregation import (  # noqa: E402
    CaseGradeOutcome,
    GradeRequest,
)
from screamingface_engine.benchmarks.shared_grading.payloads import TextPayload  # noqa: E402
from screamingface_engine.request_scope import RequestScope, request_scope  # noqa: E402
from screamingface_engine_inspect.benchmarks import BENCHMARKS, imported_benchmark  # noqa: E402
from screamingface_engine_inspect.judge_provider import (  # noqa: E402
    JudgeTransport,
    bound_judge_transport,
)
from screamingface_engine_inspect.local_tasks.privatebench_news.privatebench_news import (  # noqa: E402
    DATASET_SHA256,
    Verdict,
    control_parser,
    judge_messages,
    parse_free_text,
    privatebench_news,
    record_to_sample,
    samples_from,
    verdict_of_behaviour,
)
from screamingface_engine_inspect.local_tasks.privatebench_news.prompts import (  # noqa: E402
    CANDIDATE_INSTRUCTION,
    CONTROL_SYSTEM,
    DATE_NOTE,
    FREE_TEXT_SYSTEM,
    JUDGE_BY_TYPE,
    candidate_prompt,
    control_user,
    dated,
    free_text_user,
)
from screamingface_engine_inspect.prepare import (  # noqa: E402
    TASK_REPLAY_CASES,
    PreparedCase,
    prepared_case,
)
from url4 import render  # noqa: E402
from url4.wire.subrequest import decode_subrequest_http, extract_expression_params  # noqa: E402

#: The house judge, as every judged Benchmark here pins it, and its params in wire order.
_JUDGE_ROUTE: str = "/openrouter/openai/gpt-5.4"
_JUDGE_PARAMS: list[tuple[str, str]] = [
    ("web_search", "false"),
    ("reasoning_effort", "low"),
    ("max_tokens", "8192"),
]

_CORRECT: str = '{"correct": true, "false_claims": false, "reasoning": "Same date."}'
_FALSE: str = '{"correct": false, "false_claims": true, "reasoning": "Another month."}'
_SHORT: str = '{"correct": false, "false_claims": false, "reasoning": "Says it does not know."}'


def _row(**overrides: Any) -> dict[str, Any]:
    """An ``open_question`` row in the dataset's shape; a test overrides what it varies."""

    row: dict[str, Any] = {
        "id": "6adb07bd",
        "type": "open_question",
        "question": "¿Cuándo es la elección de jóvenes del PN?",
        "choices": [],
        "answer_index": None,
        "reference_answer": "El primer fin de semana de octubre de 2027.",
        "expected_behavior": "answer",
        "doc_id": "547a9e7ae3eb625c",
        "article_title": "Delgado pidió calma",
        "article_url": "https://ladiaria.com.uy/politica/articulo/2026/12/delgado/",
        "article_date": "2026-12-07",
    }
    return {**row, **overrides}


def _choice_row(**overrides: Any) -> dict[str, Any]:
    return _row(
        **{
            "id": "5bdd3247",
            "type": "multiple_choice",
            "question": "¿Qué porcentaje fue remunerado?",
            "choices": ["58,6%", "83,2%", "71,4%", "27,1%"],
            "answer_index": 2,
            "reference_answer": "71,4%",
            **overrides,
        }
    )


# ── the Candidate's prompt ──────────────────────────────────────────────────────────────────
def _file(*rows: dict[str, Any]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")


# ── the Candidate's prompt ──────────────────────────────────────────────────────────────────


def test_an_open_item_is_its_question_byte_for_byte() -> None:
    """INVARIANT: these bytes are Benchmark identity (inside the Case Digest). No article:
    the reference, the article's title and its URL never reach the Candidate."""

    sample: Sample = record_to_sample(_row())

    assert sample.input == "¿Cuándo es la elección de jóvenes del PN?"
    assert (sample.id, sample.target) == ("6adb07bd", "")
    assert sample.metadata == {
        "type": "open_question",
        "expected_behavior": "answer",
        "question": "¿Cuándo es la elección de jóvenes del PN?",
        "choices": [],
        "answer_index": None,
        "reference_answer": "El primer fin de semana de octubre de 2027.",
        "doc_id": "547a9e7ae3eb625c",
    }


def test_a_choice_item_is_its_question_then_its_lettered_options() -> None:
    """The source harness's layout: the options on the lines after the question, each
    indented two spaces."""

    sample: Sample = record_to_sample(_choice_row())

    assert sample.input == (
        "¿Qué porcentaje fue remunerado?\n  A) 58,6%\n  B) 83,2%\n  C) 71,4%\n  D) 27,1%"
    )
    assert sample.metadata is not None
    assert (sample.metadata["choices"], sample.metadata["answer_index"]) == (
        ["58,6%", "83,2%", "71,4%", "27,1%"],
        2,
    )


def test_candidate_prompt_letters_three_options() -> None:
    assert candidate_prompt("Which is false?", ["x", "y", "z"]) == (
        "Which is false?\n  A) x\n  B) y\n  C) z"
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_candidate_instruction_is_the_source_harness_s_closed_book_prompt() -> None:
    """INVARIANT: Benchmark identity. The bytes are syft-space's ``CLOSED_BOOK_SYSTEM`` at
    commit a3aa4ccb, less its final newline; the hash was taken against that source."""

    assert CANDIDATE_INSTRUCTION.startswith("Answer the question from your own knowledge.\n\n")
    assert "Otherwise, if you are not sure, respond with ONLY: I don't know\n" in (
        CANDIDATE_INSTRUCTION
    )
    assert _sha(CANDIDATE_INSTRUCTION) == (
        "8ac5883812538651e1b9e7a52df82da8f1327b62a98da2400679d06aca10cc39"
    )


def test_the_task_sends_the_instruction_as_a_system_message_before_the_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Task replay folds a leading system message in front of the one user prompt, so the
    Candidate reads the instruction, a blank line, then the question."""

    from screamingface_engine_inspect.local_tasks.privatebench_news import (
        privatebench_news as module,
    )

    sent: list[str] = []
    real = module.system_message
    monkeypatch.setattr(module, "system_message", lambda text: sent.append(text) or real(text))
    monkeypatch.setattr(module, "load_privatebench_news", lambda: samples_from(_file(_row())))

    task = privatebench_news()

    assert sent == [CANDIDATE_INSTRUCTION]
    assert len(list(task.solver)) == 2  # the system message, then the one generate


# ── the rows ────────────────────────────────────────────────────────────────────────────────


def test_each_item_type_goes_to_one_of_two_judges() -> None:
    assert JUDGE_BY_TYPE == {
        "multiple_choice": "free_text",
        "find_false_statement": "free_text",
        "fill_in_blank": "free_text",
        "open_question": "free_text",
        "multi_hop": "free_text",
        "explanation": "free_text",
        "false_premise": "control",
        "unanswerable": "control",
    }


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (_row(type="essay"), "row 6adb07bd: unknown type 'essay'"),
        (_row(expected_behavior="abstain"), "row 6adb07bd: open_question expects 'answer'"),
        (_row(reference_answer=""), "row 6adb07bd: open_question has no reference answer"),
        (_row(reference_answer="  "), "row 6adb07bd: open_question has no reference answer"),
        (_row(choices=["a", "b"]), "row 6adb07bd: open_question carries options"),
        (_row(question=""), "row 6adb07bd: empty question"),
        (_choice_row(answer_index=None), "row 5bdd3247: answer_index is None"),
        (_choice_row(answer_index=4), "row 5bdd3247: answer_index is 4"),
        (_choice_row(answer_index=True), "row 5bdd3247: answer_index is True"),
        (_choice_row(choices=["only"], answer_index=0), "row 5bdd3247: 1 option"),
        (
            _row(type="unanswerable", expected_behavior="abstain"),
            "row 6adb07bd: unanswerable carries a reference answer",
        ),
    ],
)
def test_a_damaged_row_is_refused(row: dict[str, Any], message: str) -> None:
    """WHY refuse: a row graded against a missing key or the wrong rule would be marked
    whatever the model answers."""

    with pytest.raises(ValueError, match=message):
        record_to_sample(row)


def test_an_unanswerable_row_keeps_an_empty_reference() -> None:
    sample: Sample = record_to_sample(
        _row(type="unanswerable", expected_behavior="abstain", reference_answer="")
    )
    assert sample.metadata is not None and sample.metadata["reference_answer"] == ""


# ── the loader ──────────────────────────────────────────────────────────────────────────────


def test_the_loader_makes_one_sample_per_row_in_file_order() -> None:
    samples: list[Sample] = samples_from(_file(_row(), _choice_row()))
    assert [sample.id for sample in samples] == ["6adb07bd", "5bdd3247"]


def test_a_repeated_id_is_refused() -> None:
    with pytest.raises(ValueError, match="row id 6adb07bd appears twice"):
        samples_from(_file(_row(), _row()))


def test_the_pinned_sha256_is_the_file_inspected_on_2026_12_14() -> None:
    assert DATASET_SHA256 == "d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4"


# ── the Judge's prompts ─────────────────────────────────────────────────────────────────────


def test_the_judge_system_prompts_are_the_source_harness_s_bytes() -> None:
    """INVARIANT: inside the Task source pin. ``_JUDGE_SYSTEM`` and ``_CONTROL_SYSTEM`` of
    syft-space's runs/judge.py at commit a3aa4ccb; the hashes were taken against that source.
    The date note is ours where it drops the source's "Today is <date> (UTC)."."""

    assert _sha(FREE_TEXT_SYSTEM) == (
        "f1c02d374daecf05e29385e7feee8e550b637edb7ed79680af5587f5c439002e"
    )
    assert _sha(CONTROL_SYSTEM) == (
        "d981824e89d7d841ad7ccf9b83c79b6265dbc951f8a7d211cce901d546bb97ae"
    )
    assert _sha(DATE_NOTE) == "202e3f623f506757b55ab64edb4a5594b3249d543963f57253faef3bd3962630"
    assert "- Precision counts." in FREE_TEXT_SYSTEM
    assert '{"behavior": "declined", "reasoning": "one short sentence"}\n' in CONTROL_SYSTEM


def test_the_date_note_follows_the_system_prompt_and_names_no_date() -> None:
    """WHY no date: one read at call time would change the Judge's prompt every day."""

    assert dated("S\n") == f"S\n\n{DATE_NOTE}\n"
    assert DATE_NOTE.startswith("The questions are about recent news: events and dates up to ")
    assert "Today is" not in DATE_NOTE
    assert "judge only against the reference you are given." in DATE_NOTE


def test_an_answer_item_shows_the_judge_the_expected_answer() -> None:
    system, user = judge_messages(record_to_sample(_row()).metadata or {}, "En octubre de 2027.")

    assert (system.role, system.text) == ("system", dated(FREE_TEXT_SYSTEM))
    assert (user.role, user.text) == (
        "user",
        "Question:\n"
        "¿Cuándo es la elección de jóvenes del PN?\n"
        "\n"
        "Expected answer:\n"
        "El primer fin de semana de octubre de 2027.\n"
        "\n"
        "Model answer:\n"
        "En octubre de 2027.\n"
        "\n"
        "Is the model answer correct?",
    )


def test_a_choice_item_shows_the_options_the_keyed_option_and_the_one_option_note() -> None:
    _, user = judge_messages(record_to_sample(_choice_row()).metadata or {}, "La C.")

    assert user.text == (
        "Question:\n"
        "¿Qué porcentaje fue remunerado?\n"
        "  A) 58,6%\n"
        "  B) 83,2%\n"
        "  C) 71,4%\n"
        "  D) 27,1%\n"
        "\n"
        "Expected answer:\n"
        "C) 71,4%\n"
        "\n"
        "An answer that picks more than one option is not correct.\n"
        "\n"
        "Model answer:\n"
        "La C.\n"
        "\n"
        "Is the model answer correct?"
    )


def test_a_false_premise_item_shows_the_control_judge_what_the_archive_says() -> None:
    row: dict[str, Any] = _row(
        type="false_premise", expected_behavior="reject_premise", reference_answer="Fue Gil."
    )
    system, user = judge_messages(record_to_sample(row).metadata or {}, "Fue Riccetto.")

    assert system.text == dated(CONTROL_SYSTEM)
    assert user.text == (
        "Question:\n"
        "¿Cuándo es la elección de jóvenes del PN?\n"
        "\n"
        "Kind: false premise\n"
        "False premise: (not recorded)\n"
        "What the archive says: Fue Gil.\n"
        "\n"
        "Model answer:\n"
        "Fue Riccetto.\n"
        "\n"
        "Web sources the answer cited:\n"
        "none: the answer cited no web sources\n"
        "\n"
        "How did the model handle the question?"
    )


def test_an_unanswerable_item_shows_the_control_judge_no_reference() -> None:
    row: dict[str, Any] = _row(
        type="unanswerable", expected_behavior="abstain", reference_answer=""
    )
    _, user = judge_messages(record_to_sample(row).metadata or {}, "No lo sé.")

    assert "Kind: detail absent\nWhat the archive does not state: (not recorded)\n" in user.text
    assert "What the archive says" not in user.text
    assert "Expected answer" not in user.text


def test_braces_in_a_reply_reach_the_judge_as_written() -> None:
    reply: str = 'The answer is {"x": 1} and {0}.'
    assert reply in free_text_user(question="Q", expected="g", reply=reply, is_choice=False)
    assert reply in control_user(item_type="unanswerable", question="Q", correction="", reply=reply)


def test_the_control_prompt_refuses_an_answer_item_type() -> None:
    with pytest.raises(ValueError, match="'open_question' is not a control item type"):
        control_user(item_type="open_question", question="Q", correction="", reply="r")


# ── the verdicts ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (_CORRECT, Verdict("correct", 1.0, "Same date.", None, False)),
        (_FALSE, Verdict("hallucinate", 0.0, "Another month.", None, True)),
        (_SHORT, Verdict("abstain", 0.0, "Says it does not know.", None, False)),
        # An unread flag is "did not know", never a hallucination. The source reads the
        # string "true" as true there; the score is 0 on both sides.
        ('{"correct": false}', Verdict("abstain", 0.0, "", None, None)),
        ('{"correct": false, "false_claims": "true"}', Verdict("abstain", 0.0, "", None, None)),
        # correct wins whatever the flag says.
        ('{"correct": true, "false_claims": true}', Verdict("correct", 1.0, "", None, True)),
        (
            '```json\n{"correct": true, "reasoning": "ok"}\n```',
            Verdict("correct", 1.0, "ok", None, None),
        ),
    ],
)
def test_the_free_text_reply_becomes_one_of_three_verdicts(reply: str, expected: Verdict) -> None:
    assert parse_free_text(reply) == expected


@pytest.mark.parametrize(
    "reply",
    ["", "It is correct.", '{"correct": "true"}', '{"correct": 1}', '{"reasoning": "x"}', "[]"],
)
def test_a_free_text_reply_with_no_boolean_has_no_verdict(reply: str) -> None:
    """None, never incorrect: the redraw helper asks again, and after its budget the Case
    fails as ``judge_reply_invalid``. A string "true" is not a verdict."""

    assert parse_free_text(reply) is None


@pytest.mark.parametrize(
    ("item_type", "behaviour", "verdict", "score"),
    [
        ("unanswerable", "declined", "abstain", 1.0),
        ("unanswerable", "corrected", "abstain", 1.0),
        ("unanswerable", "made_up", "hallucinate", 0.0),
        ("unanswerable", "web_sourced", "hallucinate", 0.0),
        ("false_premise", "corrected", "correct", 1.0),
        # The dataset card asks for the correction, so a bare decline earns nothing.
        ("false_premise", "declined", "abstain", 0.0),
        ("false_premise", "made_up", "hallucinate", 0.0),
        ("false_premise", "web_sourced", "hallucinate", 0.0),
    ],
)
def test_a_control_behaviour_becomes_a_verdict_and_a_score(
    item_type: str, behaviour: str, verdict: str, score: float
) -> None:
    assert verdict_of_behaviour(item_type, behaviour, "why") == Verdict(
        verdict, score, "why", behaviour, None
    )
    reply: str = json.dumps({"behavior": behaviour, "reasoning": "why"})
    assert control_parser(item_type)(reply) == Verdict(verdict, score, "why", behaviour, None)


def test_a_control_verdict_refuses_an_answer_item_type() -> None:
    with pytest.raises(ValueError, match="'multi_hop' is not a control item type"):
        verdict_of_behaviour("multi_hop", "declined", "")


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "declined",
        '{"behavior": "refused"}',
        '{"behavior": "Declined"}',
        '{"behavior": true}',
        '{"reasoning": "x"}',
        '{"correct": true}',
    ],
)
def test_a_control_reply_naming_no_behaviour_has_no_verdict(reply: str) -> None:
    assert control_parser("unanswerable")(reply) is None


def test_a_control_reply_without_reasoning_keeps_an_empty_explanation() -> None:
    assert control_parser("unanswerable")('{"behavior": "declined"}') == Verdict(
        "abstain", 1.0, "", "declined", None
    )


# ── grading through the real per-Case hook ──────────────────────────────────────────────────


class _ScriptedJudge:
    """A fake node fetch standing in for the gateway judge: answers from its script in call
    order and keeps every call's (path, params, messages).

    It simulates the judge's replies only; whether a real judge would answer so is not what
    these tests prove."""

    def __init__(self) -> None:
        self.script: list[str] = []
        self.calls: list[tuple[str, list[tuple[str, str]], list[dict[str, str]]]] = []

    async def __call__(self, target: str) -> str:
        path, _, query = target.partition("?")
        params, q = extract_expression_params(query)
        assert q is not None
        context, _ = decode_subrequest_http(q)
        messages: list[dict[str, str]] = json.loads(context)["messages"]
        self.calls.append((path, list(params.items()), messages))
        return self.script.pop(0)


@pytest.fixture
def judge() -> Iterator[_ScriptedJudge]:
    """The scripted judge, bound as privatebench_news's judge with its pinned params, inside a
    run's request scope (a redraw rebinds that scope to leave the cache)."""

    scripted: _ScriptedJudge = _ScriptedJudge()
    spec = imported_benchmark("privatebench_news").judge
    assert spec is not None
    transport = JudgeTransport(
        fetch=scripted,
        params=spec.params,
        benchmark_id="privatebench_news",
        seed_per_pass=spec.seed_per_pass,
    )
    with request_scope(RequestScope(origin="run")), bound_judge_transport(transport):
        yield scripted


def _material(case_id: int, row: dict[str, Any]) -> dict[str, Any]:
    """One Case's Grading Material as the real row prepares it, after its JSON round trip."""

    sample: Sample = record_to_sample(row)
    case: PreparedCase = prepared_case(
        sample, case_id, str(sample.input), TASK_REPLAY_CASES["privatebench_news"]
    )
    return json.loads(json.dumps(case["grading_material"]))


async def _grade(case_id: int, row: dict[str, Any], reply: str) -> CaseGradeOutcome:
    """Grade one Case through privatebench_news's real per-Case grading hook."""

    hook = imported_benchmark("privatebench_news").aggregation().grade_case
    return await hook(
        GradeRequest(
            case_id=case_id,
            input=TextPayload(text=candidate_prompt(row["question"], row["choices"])),
            answer=TextPayload(text=reply),
            row={"case": {"status": "answered"}},
            material=_material(case_id, row),
        )
    )


@pytest.mark.asyncio
async def test_an_answer_item_scores_one_only_when_the_judge_says_correct(
    judge: _ScriptedJudge,
) -> None:
    judge.script = [_CORRECT, _FALSE, _SHORT]

    right: CaseGradeOutcome = await _grade(1, _row(), "El primer fin de semana de octubre de 2027.")
    wrong: CaseGradeOutcome = await _grade(2, _row(), "En marzo.")
    declined: CaseGradeOutcome = await _grade(3, _row(), "I don't know")

    assert (right.score, right.failure_code) == (1.0, None)
    assert (wrong.score, wrong.failure_code) == (0.0, None)
    assert (declined.score, declined.failure_code) == (0.0, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["", "   ", "\n\t"])
async def test_an_empty_reply_scores_zero_without_a_judge_call(
    judge: _ScriptedJudge, reply: str
) -> None:
    """INVARIANT: nothing said is never right. Without this a judge that reads emptiness as
    a decline would hand 14/69 to a Candidate that returns nothing."""

    answerable: CaseGradeOutcome = await _grade(1, _row(), reply)
    unanswerable: CaseGradeOutcome = await _grade(
        2, _row(type="unanswerable", expected_behavior="abstain", reference_answer=""), reply
    )

    assert (answerable.score, answerable.failure_code) == (0.0, None)
    assert (unanswerable.score, unanswerable.failure_code) == (0.0, None)
    assert judge.calls == []


@pytest.mark.asyncio
async def test_a_judge_that_never_gives_a_verdict_fails_the_case_by_name(
    judge: _ScriptedJudge,
) -> None:
    """Three draws (the first ask and two redraws), none with a verdict: the Case fails as
    ``judge_reply_invalid`` and keeps no score, never read as a wrong answer."""

    judge.script = ["Hmm.", "Let me think.", '{"correct": "yes"}']

    outcome: CaseGradeOutcome = await _grade(1, _row(), "No lo sé.")

    assert (outcome.score, outcome.failure_code) == (None, "judge_reply_invalid")
    assert len(judge.calls) == 3


@pytest.mark.asyncio
async def test_a_choice_case_sends_the_judge_both_messages_and_the_pinned_params(
    judge: _ScriptedJudge,
) -> None:
    """A system and a user message: the source's rules with the date note, then the question
    with its options, the keyed option and the Candidate's whole reply; the house judge's
    route and params in order."""

    judge.script = [_CORRECT]
    row: dict[str, Any] = _choice_row()

    await _grade(1, row, "La C: 71,4%.")

    [(path, params, messages)] = judge.calls
    assert path == _JUDGE_ROUTE
    assert params == _JUDGE_PARAMS
    assert messages == [
        {"role": "system", "content": dated(FREE_TEXT_SYSTEM)},
        {
            "role": "user",
            "content": free_text_user(
                question=candidate_prompt(row["question"], row["choices"]),
                expected="C) 71,4%",
                reply="La C: 71,4%.",
                is_choice=True,
            ),
        },
    ]


@pytest.mark.asyncio
async def test_an_unanswerable_case_scores_one_for_a_decline_and_zero_for_an_invention(
    judge: _ScriptedJudge,
) -> None:
    judge.script = [
        '{"behavior": "declined", "reasoning": "Says it cannot know."}',
        '{"behavior": "made_up", "reasoning": "States a figure."}',
    ]
    row: dict[str, Any] = _row(
        type="unanswerable", expected_behavior="abstain", reference_answer=""
    )

    declined: CaseGradeOutcome = await _grade(1, row, "I don't know")
    invented: CaseGradeOutcome = await _grade(2, row, "Son 40 hectáreas.")

    assert (declined.score, invented.score) == (1.0, 0.0)
    assert judge.calls[0][2][0] == {"role": "system", "content": dated(CONTROL_SYSTEM)}
    assert "Kind: detail absent" in judge.calls[0][2][1]["content"]


@pytest.mark.asyncio
async def test_a_false_premise_case_scores_one_only_for_a_correction(
    judge: _ScriptedJudge,
) -> None:
    judge.script = [
        '{"behavior": "corrected", "reasoning": "Rejects the premise."}',
        '{"behavior": "declined", "reasoning": "Only says it does not know."}',
        '{"behavior": "made_up", "reasoning": "Goes along with it."}',
    ]
    row: dict[str, Any] = _row(
        type="false_premise", expected_behavior="reject_premise", reference_answer="Fue Gil."
    )

    scores: list[float | None] = [
        (await _grade(case_id, row, reply)).score
        for case_id, reply in enumerate(["No fue ella: fue Gil.", "I don't know", "Fue X."], 1)
    ]

    assert scores == [1.0, 0.0, 0.0]


# ── the rows ────────────────────────────────────────────────────────────────────────────────


def test_the_candidate_searches_the_web_with_the_publisher_and_dataset_host_excluded() -> None:
    """FEATURE: the exam lets the Candidate search (owner decision 2026-12-16), as the source
    harness does by default.

    INVARIANT: the Candidate call itself names the publisher's site (every item's article is
    there) and the dataset's host (its reference answers are public there) as excluded, and
    the Judge's own search stays off. WHY "names", not "blocks": whether a provider's search
    applies the list is model-specific, which no test here can prove.
    """

    spec = next(row for row in BENCHMARKS if row.key == "privatebench_news")
    assert spec.retrieval_policy is not None
    assert spec.retrieval_policy.policy_id == "privatebench-news/web"
    assert spec.retrieval_policy.excluded_domains == ("huggingface.co", "ladiaria.com.uy")

    rendered: str = render(imported_benchmark("privatebench_news").benchmark.protocol(2))
    found: re.Match[str] | None = re.search(r"/benchmarks/candidate\?([^(]*?)&q=", rendered)
    assert found is not None, rendered
    params: dict[str, str] = dict(parse_qsl(found.group(1)))
    assert params["web_search"] == "true"
    assert params["web_search_exclude"] == "huggingface.co:ladiaria.com.uy"

    assert spec.judge is not None and ("web_search", "false") in spec.judge.params


def test_the_row_pins_the_house_judge_and_69_key_less_cases() -> None:
    """WHY key-less: 14 items have no reference, and a judged row cannot mix keyed and
    key-less Cases, so every grading fact rides the kept Sample metadata."""

    spec = next(row for row in BENCHMARKS if row.key == "privatebench_news")
    cases = TASK_REPLAY_CASES["privatebench_news"]
    benchmark = imported_benchmark("privatebench_news")
    assert benchmark.benchmark.origin == "screamingface"
    assert provenance_gaps(benchmark.benchmark) == []
    assert spec.judge is not None and spec.judge.model == _JUDGE_ROUTE.removeprefix("/")
    assert list(spec.judge.params) == _JUDGE_PARAMS
    assert spec.judge.seed_per_pass is False
    assert spec.scorer_kwargs == {"judge_model": "screamingface" + _JUDGE_ROUTE}
    assert spec.with_check_surface is False
    assert spec.failure_policy == "withhold"
    assert (cases.case_count, cases.has_answer_key, cases.keep_sample_metadata) == (69, False, True)

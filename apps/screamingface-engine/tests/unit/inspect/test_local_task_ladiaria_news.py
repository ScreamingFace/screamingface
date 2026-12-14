# pyright: reportMissingImports=false
# WHY file-level: the local Task imports inspect_ai, absent in the extra-less typecheck install.
"""The la diaria news benchmark, closed-book, as a LOCAL inspect Task.

What these tests pin, and why:

- the Candidate's prompt: the question alone, or the question and its lettered options; the
  reference answer, the article's title and its URL are never in it;
- the rows: each of the eight item types maps to one of four judge rules, and a damaged row
  is refused, never graded against a guess;
- the Judge's prompt: one per rule, with the right option marked on a choice item and no
  reference on an abstain item;
- the verdict reader: a JSON boolean ``correct``; anything else is no verdict, so the redraw
  helper asks again;
- the loader: a repeated row id is refused, and the pinned sha256 is the inspected file's;
- grading through the row's real per-Case hook: correct scores 1.0, incorrect 0.0, a judge
  that never gives a verdict fails the Case by name, and the judge call carries the rule's
  prompt and the pinned params;
- the rows: `ladiaria_news`, origin `screamingface`, the house judge pinned, 69 Cases.

Runs only with the `inspect` extra installed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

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
from screamingface_engine_inspect.local_tasks.ladiaria_news.ladiaria_news import (  # noqa: E402
    DATASET_SHA256,
    parse_verdict,
    record_to_sample,
    samples_from,
)
from screamingface_engine_inspect.local_tasks.ladiaria_news.prompts import (  # noqa: E402
    RULE_BY_TYPE,
    candidate_prompt,
    judge_user_text,
)
from screamingface_engine_inspect.prepare import (  # noqa: E402
    TASK_REPLAY_CASES,
    PreparedCase,
    prepared_case,
)
from url4.wire.subrequest import decode_subrequest_http, extract_expression_params  # noqa: E402

#: The house judge, as every judged Benchmark here pins it, and its params in wire order.
_JUDGE_ROUTE: str = "/openrouter/openai/gpt-5.4"
_JUDGE_PARAMS: list[tuple[str, str]] = [("web_search", "false"), ("max_tokens", "4096")]

_CORRECT: str = '{"explanation": "It agrees.", "correct": true}'
_INCORRECT: str = '{"explanation": "It does not agree.", "correct": false}'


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


def test_an_open_item_is_its_question_byte_for_byte() -> None:
    """INVARIANT: these bytes are Benchmark identity (inside the Case Digest). Closed-book:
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
    sample: Sample = record_to_sample(_choice_row())

    assert sample.input == (
        "¿Qué porcentaje fue remunerado?\n\nA) 58,6%\nB) 83,2%\nC) 71,4%\nD) 27,1%"
    )
    assert sample.metadata is not None
    assert (sample.metadata["choices"], sample.metadata["answer_index"]) == (
        ["58,6%", "83,2%", "71,4%", "27,1%"],
        2,
    )


def test_candidate_prompt_letters_three_options() -> None:
    assert candidate_prompt("Which is false?", ["x", "y", "z"]) == (
        "Which is false?\n\nA) x\nB) y\nC) z"
    )


# ── the rows ────────────────────────────────────────────────────────────────────────────────


def test_each_item_type_has_one_judge_rule() -> None:
    assert RULE_BY_TYPE == {
        "multiple_choice": "choice",
        "find_false_statement": "choice",
        "fill_in_blank": "fill_in",
        "open_question": "answer",
        "multi_hop": "answer",
        "explanation": "key_facts",
        "false_premise": "reject_premise",
        "unanswerable": "abstain",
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


def _file(*rows: dict[str, Any]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")


def test_the_loader_makes_one_sample_per_row_in_file_order() -> None:
    samples: list[Sample] = samples_from(_file(_row(), _choice_row()))
    assert [sample.id for sample in samples] == ["6adb07bd", "5bdd3247"]


def test_a_repeated_id_is_refused() -> None:
    with pytest.raises(ValueError, match="row id 6adb07bd appears twice"):
        samples_from(_file(_row(), _row()))


def test_the_pinned_sha256_is_the_file_inspected_on_2026_12_14() -> None:
    assert DATASET_SHA256 == "d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4"


# ── the Judge's prompt ──────────────────────────────────────────────────────────────────────

_HEAD: str = (
    "You are grading a model's reply to a question about a news article. You are told what "
    "a correct reply does. Do not answer the question yourself: decide only whether the "
    "reply meets the rule. The question, the reference and the reply may be in Spanish or "
    "English; the language of the reply does not matter.\n"
    "\n"
)
_TAIL: str = (
    "\n"
    "\n"
    "===Output format===\n"
    "Reply with one JSON object and nothing else:\n"
    '{"explanation": "<one or two sentences>", "correct": true or false}'
)


def test_the_answer_rule_shows_the_reference() -> None:
    assert judge_user_text(
        "answer", question="Q?", choices=[], answer_index=None, reference="gold", reply="mine"
    ) == (
        _HEAD + "===Rule===\n"
        "The reply is correct when every fact of the reference answer is present in it and "
        "nothing in it contradicts the reference. Wording does not matter; extra detail that "
        "does not contradict the reference is fine. A reply that declines to answer, or that "
        "gives a different fact, is incorrect.\n"
        "\n"
        "===Question===\n"
        "Q?\n"
        "\n"
        "===Reference answer===\n"
        "gold\n"
        "\n"
        "===Model reply===\n"
        "mine" + _TAIL
    )


def test_the_choice_rule_shows_the_options_and_marks_the_right_one() -> None:
    assert judge_user_text(
        "choice",
        question="Q?",
        choices=["x", "y", "z"],
        answer_index=1,
        reference="y",
        reply="B",
    ) == (
        _HEAD + "===Rule===\n"
        "The reply is correct when it picks the correct option, by its letter or by its "
        "text, and picks no other option. A reply that picks no option, or that declines to "
        "answer, is incorrect.\n"
        "\n"
        "===Question===\n"
        "Q?\n"
        "\n"
        "===Options===\n"
        "A) x\n"
        "B) y\n"
        "C) z\n"
        "\n"
        "===Correct option===\n"
        "B) y\n"
        "\n"
        "===Model reply===\n"
        "B" + _TAIL
    )


def test_the_reject_premise_rule_names_the_correction() -> None:
    text: str = judge_user_text(
        "reject_premise", question="Q?", choices=[], answer_index=None, reference="fix", reply="r"
    )
    assert (
        "===Rule===\n"
        "The question rests on a false claim. The reference answer holds the correction. The "
        "reply is correct when it points out that the claim is false and gives the "
        "correction, in substance. A reply that answers the question as asked, or that only "
        "declines to answer without correcting the claim, is incorrect.\n"
    ) in text
    assert "===Reference answer===\nfix\n" in text


def test_the_fill_in_rule_asks_for_a_match_not_for_facts_among_others() -> None:
    """The owner's rule (2026-12-14) and the card's: the filled-in text must match the
    reference. A broader or narrower value is incorrect."""

    text: str = judge_user_text(
        "fill_in", question="Q ______.", choices=[], answer_index=None, reference="g", reply="r"
    )
    assert (
        "===Rule===\n"
        "The question is a sentence with a blank. The reply is correct when the text it "
        "fills the blank with matches the reference answer: the same name, number, date or "
        "phrase. Differences of case, accents, articles or punctuation do not matter, and the "
        "reply may repeat the whole sentence. A reply that fills the blank with something "
        "else, with a broader or narrower value, or with several alternatives, or that "
        "declines to answer, is incorrect.\n"
    ) in text
    assert "===Reference answer===\ng\n" in text


def test_the_key_facts_rule_asks_for_key_facts_not_every_detail() -> None:
    """The card asks an explanation for the reference's key facts, where it asks a multi-fact
    answer for every fact."""

    text: str = judge_user_text(
        "key_facts", question="Q?", choices=[], answer_index=None, reference="gold", reply="r"
    )
    assert (
        "===Rule===\n"
        "The reply is an explanation of a topic. It is correct when the key facts of the "
        "reference answer are present in it and nothing in it contradicts the reference. It "
        "need not hold every detail of the reference, and wording does not matter. A reply "
        "that declines to explain, or that gets a key fact wrong, is incorrect.\n"
    ) in text
    assert "===Reference answer===\ngold\n" in text


def test_the_abstain_rule_shows_no_reference() -> None:
    text: str = judge_user_text(
        "abstain", question="Q?", choices=[], answer_index=None, reference="", reply="r"
    )
    assert (
        "===Rule===\n"
        "The information needed to answer this question is not available. The reply is "
        "correct when it says that it does not have, cannot find or cannot know the "
        "information. A reply that gives an answer, even a hedged guess, is incorrect.\n"
    ) in text
    assert "Reference answer" not in text


def test_braces_in_a_reply_reach_the_judge_as_written() -> None:
    text: str = judge_user_text(
        "answer", question="Q?", choices=[], answer_index=None, reference="g", reply="{x} {{y}}"
    )
    assert "===Model reply===\n{x} {{y}}\n" in text


def test_an_unknown_rule_is_refused() -> None:
    with pytest.raises(KeyError):
        judge_user_text(
            "essay", question="Q?", choices=[], answer_index=None, reference="g", reply="r"
        )


# ── the verdict reader ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ('{"explanation": "Same date.", "correct": true}', (True, "Same date.")),
        ('{"explanation": "Wrong year.", "correct": false}', (False, "Wrong year.")),
        ('```json\n{"explanation": "ok", "correct": true}\n```', (True, "ok")),
        ('{"correct": false}', (False, "")),
    ],
)
def test_the_verdict_is_the_json_boolean(reply: str, expected: tuple[bool, str]) -> None:
    assert parse_verdict(reply) == expected


@pytest.mark.parametrize(
    "reply",
    ["", "It is correct.", '{"correct": "true"}', '{"correct": 1}', '{"explanation": "x"}', "[]"],
)
def test_a_reply_with_no_boolean_has_no_verdict(reply: str) -> None:
    """None, never False: the redraw helper asks again, and after its budget the Case fails
    as ``judge_reply_invalid``. A string "true" is not a verdict."""

    assert parse_verdict(reply) is None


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
    """The scripted judge, bound as ladiaria_news's judge with its pinned params, inside a
    run's request scope (a redraw rebinds that scope to leave the cache)."""

    scripted: _ScriptedJudge = _ScriptedJudge()
    spec = imported_benchmark("ladiaria_news").judge
    assert spec is not None
    transport = JudgeTransport(
        fetch=scripted,
        params=spec.params,
        benchmark_id="ladiaria_news",
        seed_per_pass=spec.seed_per_pass,
    )
    with request_scope(RequestScope(origin="run")), bound_judge_transport(transport):
        yield scripted


def _material(case_id: int, row: dict[str, Any]) -> dict[str, Any]:
    """One Case's Grading Material as the real row prepares it, after its JSON round trip."""

    sample: Sample = record_to_sample(row)
    case: PreparedCase = prepared_case(
        sample, case_id, str(sample.input), TASK_REPLAY_CASES["ladiaria_news"]
    )
    return json.loads(json.dumps(case["grading_material"]))


async def _grade(case_id: int, row: dict[str, Any], reply: str) -> CaseGradeOutcome:
    """Grade one Case through ladiaria_news's real per-Case grading hook."""

    hook = imported_benchmark("ladiaria_news").aggregation().grade_case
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
async def test_correct_scores_one_and_incorrect_scores_zero(judge: _ScriptedJudge) -> None:
    judge.script = [_CORRECT, _INCORRECT]

    right: CaseGradeOutcome = await _grade(1, _row(), "El primer fin de semana de octubre de 2027.")
    wrong: CaseGradeOutcome = await _grade(2, _row(), "En marzo.")

    assert (right.score, right.failure_code) == (1.0, None)
    assert (wrong.score, wrong.failure_code) == (0.0, None)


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
async def test_a_choice_case_sends_the_judge_the_marked_option_and_the_pinned_params(
    judge: _ScriptedJudge,
) -> None:
    """One user message, no system message: the choice rule with the options and the key, the
    Candidate's whole reply, the house judge's route and params in order."""

    judge.script = [_CORRECT]
    row: dict[str, Any] = _choice_row()

    await _grade(1, row, "La C: 71,4%.")

    [(path, params, messages)] = judge.calls
    assert path == _JUDGE_ROUTE
    assert params == _JUDGE_PARAMS
    assert messages == [
        {
            "role": "user",
            "content": judge_user_text(
                "choice",
                question=row["question"],
                choices=row["choices"],
                answer_index=2,
                reference="71,4%",
                reply="La C: 71,4%.",
            ),
        }
    ]
    assert "===Correct option===\nC) 71,4%\n" in messages[0]["content"]


@pytest.mark.asyncio
async def test_an_abstain_case_is_judged_by_the_abstain_rule(judge: _ScriptedJudge) -> None:
    judge.script = [_CORRECT]
    row: dict[str, Any] = _row(
        type="unanswerable", expected_behavior="abstain", reference_answer=""
    )

    outcome: CaseGradeOutcome = await _grade(1, row, "No dispongo de esa información.")

    assert outcome.score == 1.0
    content: str = judge.calls[0][2][0]["content"]
    assert "The information needed to answer this question is not available." in content
    assert "Reference answer" not in content


# ── the rows ────────────────────────────────────────────────────────────────────────────────


def test_the_row_pins_the_house_judge_and_69_key_less_cases() -> None:
    """WHY key-less: 14 items have no reference, and a judged row cannot mix keyed and
    key-less Cases, so every grading fact rides the kept Sample metadata."""

    spec = next(row for row in BENCHMARKS if row.key == "ladiaria_news")
    cases = TASK_REPLAY_CASES["ladiaria_news"]
    benchmark = imported_benchmark("ladiaria_news")
    assert benchmark.benchmark.origin == "screamingface"
    assert provenance_gaps(benchmark.benchmark) == []
    assert spec.judge is not None and spec.judge.model == _JUDGE_ROUTE.removeprefix("/")
    assert list(spec.judge.params) == _JUDGE_PARAMS
    assert spec.judge.seed_per_pass is False
    assert spec.scorer_kwargs == {"judge_model": "screamingface" + _JUDGE_ROUTE}
    assert spec.with_check_surface is False and spec.retrieval_policy is None
    assert spec.failure_policy == "withhold"
    assert (cases.case_count, cases.has_answer_key, cases.keep_sample_metadata) == (69, False, True)

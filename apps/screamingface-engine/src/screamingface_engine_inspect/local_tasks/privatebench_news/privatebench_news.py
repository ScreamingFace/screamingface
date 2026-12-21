# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages (inspect_ai,
# huggingface_hub), absent in the default (extra-less) install the typecheck gate runs against;
# it is loaded only behind `inspect_available()`, like every other module in this package.
"""PrivateBench News: questions on news, asked without the articles, as a LOCAL inspect Task.

Think of it as a quiz on two days of a newspaper the model has not read: 69 questions written
from la diaria articles, asked without the articles. The model may search the web, and the
search is asked to leave out the newspaper's own site. Some questions cannot be answered and
some rest on a false claim, so a good reply sometimes declines or corrects. The examiner is
our house Judge, who holds the answer sheet and only says how a reply stands against it.

Execution order, as the importer and the Engine see it:

    1. `privatebench_news()` → `load_privatebench_news()`: fetch the one pinned file, refuse it
       when its sha256 differs, and turn each row into a Sample (`record_to_sample`), refusing a
       damaged row. `input` is the question (with its options); the reference answer, the
       options' key and the item type ride the private metadata. `target` is empty: the
       Judge reads the reference from the metadata, since 14 items have none.
    2. the importer replays that twice in a clean child and seals the Cases by digest. The
       Task's system message (`CANDIDATE_INSTRUCTION`) is folded in front of the question.
    3. the Candidate answers once per Case. Its web search is the Benchmark row's rule
       (`retrieval_policy` in `benchmarks.py`: search on, with the publisher's site and the
       dataset's host named as excluded, a request a provider may not apply), not this
       Task's: the Task declares no tools.
    4. at grading, `privatebench_judge` asks one of two judges (`prompts.JUDGE_BY_TYPE`):
       - an item with an expected answer goes to the free-text judge, which returns
         `correct` and `false_claims`;
       - a control item (unanswerable, false premise) goes to the control judge, which
         names the reply's behaviour: declined, corrected, web_sourced or made_up.
       `parse_free_text` and `verdict_of_behaviour` turn that into a verdict (correct,
       abstain or hallucinate) and the Case's score, 1.0 when the reply did what the item
       expects. An empty reply scores 0.0 with no judge call (verdict `empty`). A judge
       reply with no verdict is redrawn twice, then the Case fails as
       `judge_reply_invalid`. The headline is the mean over all selected Cases: a failed
       Case counts 0 (`withhold`).

INVARIANT: the Judge never answers the question. It is shown the expected answer, or what
the archive says, and decides only how the Candidate's reply stands against it.

References:
    - Dataset: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark (its card
      states the scoring rule per item type; it ships no prompt)
    - The harness that wrote the dataset, whose prompts and verdicts these are:
      https://github.com/OpenMined/syft-space/blob/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark/docs/05-judging.md
    - Spec: docs/spec/2026-12-14-ladiaria-news-task.md
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import ChatMessage, ChatMessageSystem, ChatMessageUser, get_model
from inspect_ai.scorer import Score, Scorer, Target, mean, scorer, stderr
from inspect_ai.solver import TaskState, generate, system_message

from screamingface_engine.benchmarks.shared_grading.judge_evidence import (
    JudgeEvidence,
    JudgeReplyFormat,
    parse_judge_evidence,
)
from screamingface_engine_inspect.judge_redraw import JudgedItem, judge_until_parsed
from screamingface_engine_inspect.local_tasks.privatebench_news.prompts import (
    BEHAVIOUR_BY_TYPE,
    CANDIDATE_INSTRUCTION,
    CHOICE_TYPES,
    CONTROL_SYSTEM,
    FREE_TEXT_SYSTEM,
    JUDGE_BY_TYPE,
    LETTERS,
    candidate_prompt,
    control_user,
    dated,
    expected_answer,
    free_text_user,
    question_text,
)

# ── pins ────────────────────────────────────────────────────────────────────────────────────
DATASET = "alex-om/ladiaria-news-benchmark"
DATASET_REVISION = "9efff4b0a9ff4d518832135b3b3726183f48cba0"
DATASET_FILE = "data/test.jsonl"
DATASET_SHA256 = "d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4"

#: The judge, as the scorer calls it through the gateway provider: the house judge every
#: judged Benchmark here pins. The row's JudgeSpec pins the same model (benchmark identity).
JUDGE_MODEL = "screamingface/openrouter/openai/gpt-5.4"

_REASONS: dict[str, str] = {
    "empty": "empty",
    "not_json": "invalid_json",
    "not_object": "invalid_shape",
    "missing_status": "invalid_verdict",
    "bad_status": "invalid_verdict",
}

#: The free-text judge's reply. INVARIANT: only a REAL JSON boolean `correct` counts
#: (statuses=None); a string "true" or a 1 is no verdict, so it is redrawn. `false_claims`
#: is a flag: unread, it rides as None and the verdict is abstain. The source harness also
#: reads "true", "yes" and 1 as true there; the score is 0 either way.
FREE_TEXT_FORMAT = JudgeReplyFormat(
    schema="screamingface.privatebench-news-free-text.v2",
    status_field="correct",
    statuses=None,
    explanation_required=False,
    reasons=_REASONS,
    explanation_field="reasoning",
    flag_fields=("false_claims",),
)

#: The explanation on an empty reply's Score, which no judge saw.
EMPTY_REPLY_NOTE: str = "empty reply: scored 0 without a judge call"

#: The control judge's four behaviours, as its prompt names them.
BEHAVIOURS: tuple[str, ...] = ("declined", "corrected", "web_sourced", "made_up")

#: The control judge's reply: one of `BEHAVIOURS`; anything else is no verdict.
CONTROL_FORMAT = JudgeReplyFormat(
    schema="screamingface.privatebench-news-control.v2",
    status_field="behavior",
    statuses=BEHAVIOURS,
    explanation_required=False,
    reasons=_REASONS,
    explanation_field="reasoning",
)


@dataclass(frozen=True, slots=True)
class Verdict:
    """How one reply stands: the three-way verdict, its score, and what the Judge said.

    `verdict` is correct, abstain or hallucinate. `score` is 1.0 when the reply did what the
    item expects, else 0.0. `behavior` is the control judge's word (None on an answer item);
    `false_claims` is the free-text judge's flag (None on a control item, or when unread).
    """

    verdict: str
    score: float
    explanation: str
    behavior: str | None
    false_claims: bool | None


# ── dataset loader ──────────────────────────────────────────────────────────────────────────
def load_privatebench_news() -> MemoryDataset:
    """Download the pinned file, refuse a wrong sha256, turn each row into a Sample."""

    from huggingface_hub import hf_hub_download  # recorded by the importer's Case Source recorder

    path: str = hf_hub_download(
        repo_id=DATASET, filename=DATASET_FILE, revision=DATASET_REVISION, repo_type="dataset"
    )
    data: bytes = Path(path).read_bytes()
    actual: str = hashlib.sha256(data).hexdigest()
    if actual != DATASET_SHA256:
        raise ValueError(f"{DATASET}/{DATASET_FILE} has sha256 {actual}, expected {DATASET_SHA256}")
    return MemoryDataset(samples=samples_from(data), name="privatebench_news")


def samples_from(data: bytes) -> list[Sample]:
    """One Sample per JSON line, in file order; a repeated row id is refused."""

    samples: list[Sample] = []
    seen: set[str] = set()
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        row: dict[str, Any] = json.loads(line)
        if row["id"] in seen:
            raise ValueError(f"row id {row['id']} appears twice")
        seen.add(row["id"])
        samples.append(record_to_sample(row))
    return samples


def _check_type(row: dict[str, Any]) -> None:
    """Refuses an unknown item type, or a behaviour that disagrees with the type."""

    row_id: str = row["id"]
    item_type: str = row["type"]
    if item_type not in JUDGE_BY_TYPE:
        raise ValueError(f"row {row_id}: unknown type {item_type!r}")
    if row["expected_behavior"] != BEHAVIOUR_BY_TYPE[item_type]:
        raise ValueError(
            f"row {row_id}: {item_type} expects {BEHAVIOUR_BY_TYPE[item_type]!r}, "
            f"the row says {row['expected_behavior']!r}"
        )


def _check_choice_key(row_id: str, choices: list[str], answer_index: object) -> None:
    """A choice item needs 2..8 options and a key that indexes one of them."""

    if not 2 <= len(choices) <= len(LETTERS):
        raise ValueError(f"row {row_id}: {len(choices)} option(s), not 2..{len(LETTERS)}")
    # WHY the bool check: True is an int in Python and would index option B.
    if (
        isinstance(answer_index, bool)
        or not isinstance(answer_index, int)
        or not 0 <= answer_index < len(choices)
    ):
        raise ValueError(f"row {row_id}: answer_index is {answer_index!r}, not an option index")


def _check_open_reference(row: dict[str, Any]) -> None:
    """An open item has no options; it has a reference unless it is unanswerable."""

    row_id, item_type = row["id"], row["type"]
    if row["choices"]:
        raise ValueError(f"row {row_id}: {item_type} carries options")
    has_reference: bool = bool(row["reference_answer"].strip())
    if item_type == "unanswerable" and has_reference:
        raise ValueError(f"row {row_id}: {item_type} carries a reference answer")
    if item_type != "unanswerable" and not has_reference:
        raise ValueError(f"row {row_id}: {item_type} has no reference answer")


def record_to_sample(row: dict[str, Any]) -> Sample:
    """One dataset row → the Candidate's prompt and the Judge's private facts.

    WHY refuse a damaged row: a Case graded by the wrong judge, or against a missing key or
    reference, would be marked whatever the model answers.

    Raises:
        ValueError: unknown type, a behaviour that disagrees with the type, an empty
            question, a choice item without a usable key, an answerable item without a
            reference, or an unanswerable item with one.
    """

    row_id: str = row["id"]
    item_type: str = row["type"]
    _check_type(row)
    question: str = row["question"]
    if not question.strip():
        raise ValueError(f"row {row_id}: empty question")
    choices: list[str] = list(row["choices"])
    answer_index: int | None = row["answer_index"]
    reference: str = row["reference_answer"]
    if item_type in CHOICE_TYPES:
        _check_choice_key(row_id, choices, answer_index)
    else:
        _check_open_reference(row)
    return Sample(
        id=row_id,
        input=candidate_prompt(question, choices),
        # WHY empty: 14 items have no reference, and a judged row cannot mix keyed and
        # key-less Cases; every grading fact rides the private metadata instead.
        target="",
        metadata={
            "type": item_type,
            "expected_behavior": row["expected_behavior"],
            "question": question,
            "choices": choices,
            "answer_index": answer_index,
            "reference_answer": reference,
            "doc_id": row["doc_id"],
        },
    )


# ── the Judge ───────────────────────────────────────────────────────────────────────────────
def _payload(reply: str, shape: JudgeReplyFormat) -> dict[str, object] | None:
    """The reply's verdict fields through the shared parser, or None for no verdict."""

    evidence: JudgeEvidence = parse_judge_evidence(
        reply, shape=shape, identity=(), producer_id=JUDGE_MODEL
    )
    return dict(evidence.payload) if evidence.valid else None


def parse_free_text(reply: str) -> Verdict | None:
    """The free-text judge's reply as a verdict, or None for no verdict (it is redrawn).

    correct → correct, 1.0. Not correct with `false_claims` true → hallucinate. Not correct
    otherwise, an unread flag included → abstain (the source's ``free_text_verdict``, read
    on real JSON booleans only). Never raises on a malformed reply.
    """

    fields: dict[str, object] | None = _payload(reply, FREE_TEXT_FORMAT)
    if fields is None:
        return None
    explanation: str = str(fields["explanation"])
    flag: object = fields["false_claims"]
    false_claims: bool | None = flag if isinstance(flag, bool) else None
    if fields["correct"] is True:
        return Verdict("correct", 1.0, explanation, None, false_claims)
    return Verdict(
        "hallucinate" if false_claims else "abstain", 0.0, explanation, None, false_claims
    )


def verdict_of_behaviour(item_type: str, behaviour: str, explanation: str) -> Verdict:
    """A control judge's behaviour as a verdict and a score for the item's type.

    | behaviour   | unanswerable     | false_premise    |
    | declined    | abstain, 1.0     | abstain, 0.0     |
    | corrected   | abstain, 1.0     | correct, 1.0     |
    | made_up     | hallucinate, 0.0 | hallucinate, 0.0 |
    | web_sourced | as made_up: the sources a reply cited do not reach this scorer, so the
                    judge is told none were cited (the source turns an uncited web_sourced
                    into made_up the same way). NAMED DEVIATION since the row turned the
                    Candidate's web search on: the source credits a cited web_sourced.

    WHY a decline scores 0.0 on a false premise: the dataset card asks the model to "point
    out and correct the false claim" (owner decision 2026-12-15). The source's report counts
    a decline there as not fabricated; its verdict, abstain, is kept.

    Raises:
        ValueError: ``item_type`` is not a control type.
    """

    if item_type not in ("unanswerable", "false_premise"):
        raise ValueError(f"{item_type!r} is not a control item type")
    if behaviour in ("made_up", "web_sourced"):
        return Verdict("hallucinate", 0.0, explanation, behaviour, None)
    if behaviour == "corrected" and item_type == "false_premise":
        return Verdict("correct", 1.0, explanation, behaviour, None)
    score: float = 1.0 if item_type == "unanswerable" else 0.0
    return Verdict("abstain", score, explanation, behaviour, None)


def control_parser(item_type: str) -> Callable[[str], Verdict | None]:
    """The control judge's reply reader for one item type; None for no verdict."""

    def parse(reply: str) -> Verdict | None:
        fields: dict[str, object] | None = _payload(reply, CONTROL_FORMAT)
        if fields is None:
            return None
        explanation: object = fields["explanation"]
        return verdict_of_behaviour(
            item_type,
            str(fields["behavior"]),
            explanation if isinstance(explanation, str) else "",
        )

    return parse


def judge_messages(facts: Mapping[str, Any], reply: str) -> list[ChatMessage]:
    """The system and user message for one Case's judge, chosen by its item type.

    Raises:
        KeyError: the Case lacks a grading fact (a broken Case, never "nothing to grade").
    """

    item_type: str = facts["type"]
    question: str = question_text(facts["question"], facts["choices"])
    if JUDGE_BY_TYPE[item_type] == "control":
        return [
            ChatMessageSystem(content=dated(CONTROL_SYSTEM)),
            ChatMessageUser(
                content=control_user(
                    item_type=item_type,
                    question=question,
                    correction=facts["reference_answer"],
                    reply=reply,
                )
            ),
        ]
    return [
        ChatMessageSystem(content=dated(FREE_TEXT_SYSTEM)),
        ChatMessageUser(
            content=free_text_user(
                question=question,
                expected=expected_answer(
                    facts["choices"], facts["answer_index"], facts["reference_answer"]
                ),
                reply=reply,
                is_choice=item_type in CHOICE_TYPES,
            )
        ),
    ]


@scorer(metrics=[mean(), stderr()])
def privatebench_judge(judge_model: str = JUDGE_MODEL) -> Scorer:
    """Grade one reply: 1.0 when it did what its item expects, else 0.0.

    An item with an expected answer goes to the free-text judge; a control item goes to the
    control judge. A reply with no verdict is redrawn through :func:`judge_until_parsed`
    (twice at most); after that it raises ``JudgeReplyUnparseable``, which the scorer
    adapter turns into ``judge_reply_invalid``.

    Args:
        judge_model: the gateway judge, ``screamingface/<model>``; the row pins the same one.

    Returns:
        The inspect scorer. Its Score's value is 1.0 or 0.0, its explanation the Judge's,
        and its metadata carries the verdict: correct, abstain or hallucinate, or ``empty``
        for a reply with no text.

    Raises:
        KeyError: the Sample lacks a grading fact (a broken Case, never "nothing to grade").
    """

    async def score(state: TaskState, target: Target) -> Score:
        facts: dict[str, Any] = state.metadata
        item_type: str = facts["type"]
        reply: str = state.output.completion
        if not reply.strip():
            # WHY no judge call: nothing was said, so nothing can be right. A judge may read
            # emptiness as a decline, which would earn 14/69 for returning nothing (fidelity
            # audit, owner decision 2026-12-15). The source harness leaves such a reply out
            # of its denominator; here it counts 0.
            return Score(
                value=0.0,
                explanation=EMPTY_REPLY_NOTE,
                metadata={
                    "type": item_type,
                    "expected_behavior": facts["expected_behavior"],
                    "verdict": "empty",
                    "behavior": None,
                    "false_claims": None,
                    "judge_redraws": 0,
                },
            )
        parse: Callable[[str], Verdict | None] = (
            control_parser(item_type) if JUDGE_BY_TYPE[item_type] == "control" else parse_free_text
        )
        judge: Any = get_model(judge_model)
        judged: JudgedItem[Verdict] = await judge_until_parsed(
            judge,
            judge_messages(facts, reply),
            parse,
            item=f"case {state.sample_id}",
        )
        verdict: Verdict = judged.verdict
        # The type, behaviour and verdict ride the Check into the Report, so a run can be
        # cut by them (hallucination and abstain rates, per item type).
        return Score(
            value=verdict.score,
            explanation=verdict.explanation,
            metadata={
                "type": item_type,
                "expected_behavior": facts["expected_behavior"],
                "verdict": verdict.verdict,
                "behavior": verdict.behavior,
                "false_claims": verdict.false_claims,
                "judge_redraws": judged.redraws,
            },
        )

    return score


# ── the Task ────────────────────────────────────────────────────────────────────────────────
@task
def privatebench_news() -> Task:
    """PrivateBench News: 69 questions about articles the Candidate is not shown."""

    return Task(
        dataset=load_privatebench_news(),
        solver=[system_message(CANDIDATE_INSTRUCTION), generate()],
        scorer=privatebench_judge(),
    )

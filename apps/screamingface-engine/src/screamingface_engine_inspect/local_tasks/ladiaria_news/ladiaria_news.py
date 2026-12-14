# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages (inspect_ai,
# huggingface_hub), absent in the default (extra-less) install the typecheck gate runs against;
# it is loaded only behind `inspect_available()`, like every other module in this package.
"""The la diaria news benchmark, closed-book, as a LOCAL inspect Task.

Think of it as a quiz on two days of a newspaper the model has not read: 69 questions written
from la diaria articles, asked without the articles. Some questions cannot be answered and
some rest on a false claim, so a good reply sometimes declines or corrects. The examiner is
our house Judge, who holds the answer sheet and only says whether a reply agrees with it.

Execution order, as the importer and the Engine see it:

    1. `ladiaria_news()` → `load_ladiaria_news()`: fetch the one pinned file, refuse it when
       its sha256 differs, and turn each row into a Sample (`record_to_sample`), refusing a
       damaged row. `input` is the Candidate's whole prompt; the reference answer, the
       options' key and the item type ride the private metadata. `target` is empty: the
       Judge reads the reference from the metadata, since 14 items have none.
    2. the importer replays that twice in a clean child and seals the Cases by digest.
    3. the Candidate answers once per Case, with no tools and no retrieval.
    4. at grading, `ladiaria_judge` sends the Judge one message built for the Case's rule
       (choice, fill-in, answer, key facts, reject the premise, abstain). `"correct": true`
       scores 1.0, false 0.0. A reply with no verdict is redrawn twice, then the Case fails as
       `judge_reply_invalid`. The headline is the mean over all selected Cases: a failed
       Case counts 0 (`withhold`).

INVARIANT: the Judge never answers the question. It is shown the right outcome and decides
only whether the Candidate's reply meets the rule (`prompts.JUDGE_RULES`).

References:
    - Dataset: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark (its card
      states the scoring rule per item type; it ships no prompt and no harness)
    - Spec: docs/spec/2026-12-14-ladiaria-news-task.md
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import ChatMessage, ChatMessageUser, get_model
from inspect_ai.scorer import Score, Scorer, Target, mean, scorer, stderr
from inspect_ai.solver import TaskState, generate

from screamingface_engine.benchmarks.shared_grading.judge_evidence import (
    JudgeEvidence,
    JudgeReplyFormat,
    parse_judge_evidence,
)
from screamingface_engine_inspect.judge_redraw import JudgedItem, judge_until_parsed
from screamingface_engine_inspect.local_tasks.ladiaria_news.prompts import (
    BEHAVIOUR_BY_RULE,
    LETTERS,
    RULE_BY_TYPE,
    candidate_prompt,
    judge_user_text,
)

# ── pins ────────────────────────────────────────────────────────────────────────────────────
DATASET = "alex-om/ladiaria-news-benchmark"
DATASET_REVISION = "9efff4b0a9ff4d518832135b3b3726183f48cba0"
DATASET_FILE = "data/test.jsonl"
DATASET_SHA256 = "d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4"

#: The judge, as the scorer calls it through the gateway provider: the house judge every
#: judged Benchmark here pins. The row's JudgeSpec pins the same model (benchmark identity).
JUDGE_MODEL = "screamingface/openrouter/openai/gpt-5.4"

#: The Judge's reply dialect. INVARIANT: only a REAL JSON boolean counts (statuses=None); a
#: string "true" or a 1 is no verdict, so it is redrawn.
VERDICT_FORMAT = JudgeReplyFormat(
    schema="screamingface.ladiaria-news-verdict.v1",
    status_field="correct",
    statuses=None,
    explanation_required=False,
    reasons={
        "empty": "empty",
        "not_json": "invalid_json",
        "not_object": "invalid_shape",
        "missing_status": "invalid_correct",
        "bad_status": "invalid_correct",
    },
)


# ── dataset loader ──────────────────────────────────────────────────────────────────────────
def load_ladiaria_news() -> MemoryDataset:
    """Download the pinned file, refuse a wrong sha256, turn each row into a Sample."""

    from huggingface_hub import hf_hub_download  # recorded by the importer's Case Source recorder

    path: str = hf_hub_download(
        repo_id=DATASET, filename=DATASET_FILE, revision=DATASET_REVISION, repo_type="dataset"
    )
    data: bytes = Path(path).read_bytes()
    actual: str = hashlib.sha256(data).hexdigest()
    if actual != DATASET_SHA256:
        raise ValueError(f"{DATASET}/{DATASET_FILE} has sha256 {actual}, expected {DATASET_SHA256}")
    return MemoryDataset(samples=samples_from(data), name="ladiaria_news")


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


def _rule_for(row: dict[str, Any]) -> str:
    """The judge rule for the row's type; refuses an unknown type or a disagreeing behaviour."""

    row_id: str = row["id"]
    item_type: str = row["type"]
    if item_type not in RULE_BY_TYPE:
        raise ValueError(f"row {row_id}: unknown type {item_type!r}")
    rule: str = RULE_BY_TYPE[item_type]
    if row["expected_behavior"] != BEHAVIOUR_BY_RULE[rule]:
        raise ValueError(
            f"row {row_id}: {item_type} expects {BEHAVIOUR_BY_RULE[rule]!r}, "
            f"the row says {row['expected_behavior']!r}"
        )
    return rule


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


def _check_open_reference(row: dict[str, Any], rule: str) -> None:
    """An open item has no options; it has a reference unless its rule is abstain."""

    row_id, item_type = row["id"], row["type"]
    if row["choices"]:
        raise ValueError(f"row {row_id}: {item_type} carries options")
    has_reference: bool = bool(row["reference_answer"].strip())
    if rule == "abstain" and has_reference:
        raise ValueError(f"row {row_id}: {item_type} carries a reference answer")
    if rule != "abstain" and not has_reference:
        raise ValueError(f"row {row_id}: {item_type} has no reference answer")


def record_to_sample(row: dict[str, Any]) -> Sample:
    """One dataset row → the Candidate's prompt and the Judge's private facts.

    WHY refuse a damaged row: a Case graded by the wrong rule, or against a missing key or
    reference, would be marked whatever the model answers.

    Raises:
        ValueError: unknown type, a behaviour that disagrees with the type, an empty
            question, a choice item without a usable key, an answerable item without a
            reference, or an unanswerable item with one.
    """

    row_id: str = row["id"]
    item_type: str = row["type"]
    rule: str = _rule_for(row)
    question: str = row["question"]
    if not question.strip():
        raise ValueError(f"row {row_id}: empty question")
    choices: list[str] = list(row["choices"])
    answer_index: int | None = row["answer_index"]
    reference: str = row["reference_answer"]
    if rule == "choice":
        _check_choice_key(row_id, choices, answer_index)
    else:
        _check_open_reference(row, rule)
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
def parse_verdict(reply: str) -> tuple[bool, str] | None:
    """The Judge's verdict (True = correct) and its explanation, or None for no verdict.

    Never raises on a malformed reply: None sends it back through the redraw helper.
    """

    evidence: JudgeEvidence = parse_judge_evidence(
        reply, shape=VERDICT_FORMAT, identity=(), producer_id=JUDGE_MODEL
    )
    if not evidence.valid:
        return None
    fields: dict[str, object] = dict(evidence.payload)
    explanation: object = fields.get("explanation")
    return fields["correct"] is True, explanation if isinstance(explanation, str) else ""


@scorer(metrics=[mean(), stderr()])
def ladiaria_judge(judge_model: str = JUDGE_MODEL) -> Scorer:
    """Grade one reply by its Case's rule: correct scores 1.0, incorrect 0.0.

    The Judge sees the question, the right outcome (the marked option, the reference answer,
    or neither for an abstain Case) and the Candidate's whole reply. A reply with no verdict
    is redrawn through :func:`judge_until_parsed` (twice at most); after that it raises
    ``JudgeReplyUnparseable``, which the scorer adapter turns into ``judge_reply_invalid``.

    Args:
        judge_model: the gateway judge, ``screamingface/<model>``; the row pins the same one.

    Returns:
        The inspect scorer. Its Score's value is 1.0 or 0.0, its explanation the Judge's.

    Raises:
        KeyError: the Sample lacks a grading fact (a broken Case, never "nothing to grade").
    """

    async def score(state: TaskState, target: Target) -> Score:
        facts: dict[str, Any] = state.metadata
        item_type: str = facts["type"]
        prompt: list[ChatMessage] = [
            ChatMessageUser(
                content=judge_user_text(
                    RULE_BY_TYPE[item_type],
                    question=facts["question"],
                    choices=facts["choices"],
                    answer_index=facts["answer_index"],
                    reference=facts["reference_answer"],
                    reply=state.output.completion,
                )
            )
        ]
        judge: Any = get_model(judge_model)
        judged: JudgedItem[tuple[bool, str]] = await judge_until_parsed(
            judge, prompt, parse_verdict, item=f"case {state.sample_id}"
        )
        correct, explanation = judged.verdict
        # The type and behaviour ride the Check into the Report, so a run can be cut by them.
        return Score(
            value=1.0 if correct else 0.0,
            explanation=explanation,
            metadata={
                "type": item_type,
                "expected_behavior": facts["expected_behavior"],
                "judge_redraws": judged.redraws,
            },
        )

    return score


# ── the Task ────────────────────────────────────────────────────────────────────────────────
@task
def ladiaria_news() -> Task:
    """la diaria news, closed-book: 69 questions about articles the Candidate is not shown."""

    return Task(dataset=load_ladiaria_news(), solver=generate(), scorer=ladiaria_judge())

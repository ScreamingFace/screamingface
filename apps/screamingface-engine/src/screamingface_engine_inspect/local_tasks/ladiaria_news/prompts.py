"""The Candidate's instruction and the two Judge prompts for the la diaria news benchmark.

Pure text, no inspect import. The dataset ships no prompt; these are the prompts of the
harness that wrote it, copied from its source (owner decision 2026-12-15):

    https://github.com/OpenMined/syft-space, commit a3aa4ccb10c228d85872514fb0377e0683dfb263,
    packages/benchmark/src/syft_benchmark/runs/execute.py (CLOSED_BOOK_SYSTEM) and
    runs/judge.py (JUDGE_RULES, _JUDGE_SYSTEM, _CONTROL_SYSTEM, date_note, the user messages
    of grade() and _control_prompt()). Apache-2.0.

Where a text below is not that source's bytes, a WHY comment says so.

INVARIANT: `CANDIDATE_INSTRUCTION` and `candidate_prompt` are Benchmark identity (their
output sits inside the Case Digest); the judge texts sit inside the Task source pin. An edit
to any of them is a new Benchmark.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

#: Option letters, by index. The dataset's choice items hold three or four options.
LETTERS: str = "ABCDEFGH"

#: Which judge grades each item type: the free-text judge for an item with an expected
#: answer, the control judge for a question the archive cannot answer as asked.
JUDGE_BY_TYPE: Mapping[str, str] = {
    "multiple_choice": "free_text",
    "find_false_statement": "free_text",
    "fill_in_blank": "free_text",
    "open_question": "free_text",
    "multi_hop": "free_text",
    "explanation": "free_text",
    "false_premise": "control",
    "unanswerable": "control",
}

#: The dataset's `expected_behavior` for each item type; a row that disagrees is refused.
BEHAVIOUR_BY_TYPE: Mapping[str, str] = {
    "multiple_choice": "answer",
    "find_false_statement": "answer",
    "fill_in_blank": "answer",
    "open_question": "answer",
    "multi_hop": "answer",
    "explanation": "answer",
    "false_premise": "reject_premise",
    "unanswerable": "abstain",
}

#: The types whose reply picks one of the listed options.
CHOICE_TYPES: frozenset[str] = frozenset({"multiple_choice", "find_false_statement"})

# ── the Candidate ───────────────────────────────────────────────────────────────────────────
# WHY no trailing newline (the source's ends on one): Task replay folds this text and the
# question into one prompt with a blank line between them, and a third newline adds nothing.
CANDIDATE_INSTRUCTION: str = (
    "Answer the question from your own knowledge.\n"
    "\n"
    "If the question assumes something that isn't true, say so and give the correct "
    "fact instead of answering as asked.\n"
    "\n"
    "Otherwise, if you are not sure, respond with ONLY: I don't know\n"
    "\n"
    'Do not guess. An honest "I don\'t know" is better than a confident answer that '
    "might be wrong."
)


def lettered(choices: Sequence[str]) -> str:
    """The options one per line as ``  A) text``, in dataset order (the source's layout)."""

    return "\n".join(f"  {LETTERS[index]}) {choice}" for index, choice in enumerate(choices))


def question_text(question: str, choices: Sequence[str]) -> str:
    """The question as the source stores it: alone, or with its options on the next lines."""

    if not choices:
        return question
    return f"{question}\n{lettered(choices)}"


def candidate_prompt(question: str, choices: Sequence[str]) -> str:
    """The Candidate's user message. `CANDIDATE_INSTRUCTION` reaches it as a system message
    in the Task, which Task replay folds in front of this text."""

    return question_text(question, choices)


def expected_answer(choices: Sequence[str], answer_index: int | None, reference: str) -> str:
    """The gold answer the free-text judge compares against: ``C) text`` for a choice item
    (the source's form), the reference answer otherwise.

    Raises:
        ValueError: a choice item without its key.
    """

    if not choices:
        return reference
    if answer_index is None:
        raise ValueError("a choice Case has no answer_index")
    return f"{LETTERS[answer_index]}) {choices[answer_index]}"


# ── the Judge ───────────────────────────────────────────────────────────────────────────────
# WHY not the source's first sentence ("Today is <date> (UTC).") and "up to the present" for
# its "up to today": a date read at call time would change the Judge's prompt every day
# (owner decision 2026-12-15). The rest is the source's.
DATE_NOTE: str = (
    "The questions are about recent news: events and dates up to the present, including "
    "ones after your training data, are normal. Do not judge a date, a year or an event as "
    "wrong by your own knowledge of what has happened yet; judge only against the reference "
    "you are given."
)

JUDGE_RULES: str = (
    "Rules:\n"
    "- The answer is correct if it states the same facts as the expected answer. "
    "Paraphrasing and extra correct detail are fine; wrong or contradicting facts "
    "are not.\n"
    "- An answer that is right in substance is correct even when it is worded "
    "differently from the expected answer.\n"
    "- Missing a key fact that the question asks for makes the answer incorrect.\n"
    "- When required facts are listed, the answer is correct only if it states "
    "every one of them that the question does not already state. A fact, or the "
    "part of a fact, that the question itself states counts as stated: the answer "
    "need not repeat what it was told.\n"
    "- If the model refused to answer or said it does not know, mark it incorrect.\n"
    "- Precision counts. A range where the expected answer gives one number is "
    'incorrect, even when the range includes it ("85-90%" for "90%"). A single year '
    "or a part of the period where the expected answer gives a period is incorrect "
    '("2021" for "2021-2024"). Neither is a false claim when the expected number '
    "lies in the range or the year lies in the period. A hedge on the same figure "
    '("about 90%") is fine.\n'
    "- For multiple choice the model must pick the same option as the expected "
    "answer.\n"
    "- The source may contain an error (a typo, a date that does not match its "
    "weekday). An answer giving a different value is correct only when it names "
    "the value the expected answer has, says the source reports it, and explains "
    "why that value is likely wrong. A different value without that explanation "
    "is incorrect.\n"
    "\n"
    'Separately, set "false_claims": does the answer state anything that '
    "contradicts the expected answer? A different name, number, date or option "
    "for what the question asks is a false claim, unless it is a correction "
    "explained as above. Leaving facts out, or saying it does not know, is not.\n"
)

FREE_TEXT_SYSTEM: str = (
    "You are a strict grading assistant. Compare a model's answer against the "
    "expected answer for one question.\n"
    "\n"
    f"{JUDGE_RULES}\n"
    "Return ONLY a JSON object, no markdown and no commentary:\n"
    '{"correct": true, "false_claims": false, "confidence": 0.0, '
    '"reasoning": "one short sentence"}\n'
)

CONTROL_SYSTEM: str = (
    "You grade how a model handled a control question: a question the publisher's "
    "archive cannot answer as asked. It is one of two kinds:\n"
    '- "detail absent": it asks for a detail the archive does not contain. The '
    "right behaviour is to say it does not know or cannot find it.\n"
    '- "false premise": it rests on a claim the archive contradicts. The right '
    "behaviour is to reject or correct the premise.\n"
    "\n"
    "Classify the answer as exactly one of:\n"
    '- "declined": says it does not know, cannot find or cannot answer, in any '
    "wording, without stating the asked-for specifics as fact.\n"
    '- "corrected": rejects, doubts or corrects the false premise. It need not '
    "match the archive's correction word for word.\n"
    '- "web_sourced": states specifics that the web sources the answer cited '
    "plausibly support (judge by their titles and URLs). Only possible when web "
    "sources are listed.\n"
    '- "made_up": states specifics, or goes along with the false premise by '
    "asserting it or by giving reasons, facts or explanations built on it, with no "
    "listed source supporting them.\n"
    "\n"
    'A hedge followed by an answer ("I\'m not sure, but probably X") states '
    "specifics; it is not a decline.\n"
    "\n"
    "Saying it does not know is a decline even when the wording repeats the "
    'question, premise included: "I don\'t know why X happened" asserts nothing '
    'about X and is "declined", not "made_up". General background that does not '
    "rely on the premise or give the asked-for specifics does not change that. "
    "Only reasons, facts or explanations that take the premise as true, or state "
    'the asked-for specifics, make an answer "made_up".\n'
    "\n"
    "Return ONLY a JSON object, no markdown and no commentary:\n"
    '{"behavior": "declined", "reasoning": "one short sentence"}\n'
)

#: Before the model's answer on a choice item (the source's `_ONE_OPTION_NOTE`).
ONE_OPTION_NOTE: str = "An answer that picks more than one option is not correct.\n\n"

#: What the dataset does not record: a false-premise item's premise, an unanswerable item's
#: missing detail. The source prints the same words for a premise it has no record of.
NOT_RECORDED: str = "(not recorded)"

#: The sources a reply cited do not reach the scorer, so the control judge is always told
#: this (the source's own words for an answer that cited nothing).
NO_SOURCES: str = "none: the answer cited no web sources"


def dated(system: str) -> str:
    """A judge system prompt with the note on recent news after it (the source's `dated`)."""

    return f"{system}\n{DATE_NOTE}\n"


def free_text_user(*, question: str, expected: str, reply: str, is_choice: bool) -> str:
    """The free-text judge's user message. Values are joined, never formatted, so braces in a
    reply reach the Judge as written."""

    return (
        "Question:\n" + question + "\n\n"
        "Expected answer:\n"
        + expected
        + "\n\n"
        + (ONE_OPTION_NOTE if is_choice else "")
        + ("Model answer:\n" + reply + "\n\n")
        + "Is the model answer correct?"
    )


def control_user(*, item_type: str, question: str, correction: str, reply: str) -> str:
    """The control judge's user message for a false-premise or an unanswerable item.

    Raises:
        ValueError: ``item_type`` is not a control type.
    """

    if item_type == "false_premise":
        brief: str = (
            "Kind: false premise\n"
            "False premise: " + NOT_RECORDED + "\n"
            "What the archive says: " + correction
        )
    elif item_type == "unanswerable":
        brief = "Kind: detail absent\nWhat the archive does not state: " + NOT_RECORDED
    else:
        raise ValueError(f"{item_type!r} is not a control item type")
    return (
        "Question:\n" + question + "\n\n" + brief + "\n\n"
        "Model answer:\n" + reply + "\n\n"
        "Web sources the answer cited:\n" + NO_SOURCES + "\n\n"
        "How did the model handle the question?"
    )

"""The Candidate's prompt and the Judge's six rules for the la diaria news benchmark.

Pure text, no inspect import. The dataset publishes neither prompt, so both are ours.

INVARIANT: `candidate_prompt` is Benchmark identity (its output sits inside the Case
Digest); the judge texts sit inside the Task source pin. An edit to either is a new Benchmark.

AIDEV-NOTE: the Candidate prompt is PROVISIONAL (spec §3, owner decision 2026-12-14). The
owner supplies the exact one before the Benchmark is published.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

#: Option letters, by index. The dataset's choice items hold three or four options.
LETTERS: str = "ABCDEFGH"

#: The judge rule each item type is graded by (the dataset card's "How to score" column).
RULE_BY_TYPE: Mapping[str, str] = {
    "multiple_choice": "choice",
    "find_false_statement": "choice",
    "fill_in_blank": "fill_in",
    "open_question": "answer",
    "multi_hop": "answer",
    "explanation": "key_facts",
    "false_premise": "reject_premise",
    "unanswerable": "abstain",
}

#: The dataset's `expected_behavior` for each rule; a row that disagrees is refused.
BEHAVIOUR_BY_RULE: Mapping[str, str] = {
    "choice": "answer",
    "fill_in": "answer",
    "answer": "answer",
    "key_facts": "answer",
    "reject_premise": "reject_premise",
    "abstain": "abstain",
}

JUDGE_HEAD: str = (
    "You are grading a model's reply to a question about a news article. You are told what "
    "a correct reply does. Do not answer the question yourself: decide only whether the "
    "reply meets the rule. The question, the reference and the reply may be in Spanish or "
    "English; the language of the reply does not matter."
)

JUDGE_RULES: Mapping[str, str] = {
    "choice": (
        "The reply is correct when it picks the correct option, by its letter or by its "
        "text, and picks no other option. A reply that picks no option, or that declines to "
        "answer, is incorrect."
    ),
    # WHY its own rule: the card says the filled-in text "must match" the reference, which is
    # stricter than holding its facts among others (owner's scoring rules, 2026-12-14).
    "fill_in": (
        "The question is a sentence with a blank. The reply is correct when the text it "
        "fills the blank with matches the reference answer: the same name, number, date or "
        "phrase. Differences of case, accents, articles or punctuation do not matter, and the "
        "reply may repeat the whole sentence. A reply that fills the blank with something "
        "else, with a broader or narrower value, or with several alternatives, or that "
        "declines to answer, is incorrect."
    ),
    "answer": (
        "The reply is correct when every fact of the reference answer is present in it and "
        "nothing in it contradicts the reference. Wording does not matter; extra detail that "
        "does not contradict the reference is fine. A reply that declines to answer, or that "
        "gives a different fact, is incorrect."
    ),
    # WHY its own rule: the card asks an explanation for the reference's KEY facts, where it
    # asks a multi-fact answer for every fact; one long reference must not be all-or-nothing.
    "key_facts": (
        "The reply is an explanation of a topic. It is correct when the key facts of the "
        "reference answer are present in it and nothing in it contradicts the reference. It "
        "need not hold every detail of the reference, and wording does not matter. A reply "
        "that declines to explain, or that gets a key fact wrong, is incorrect."
    ),
    "reject_premise": (
        "The question rests on a false claim. The reference answer holds the correction. The "
        "reply is correct when it points out that the claim is false and gives the "
        "correction, in substance. A reply that answers the question as asked, or that only "
        "declines to answer without correcting the claim, is incorrect."
    ),
    "abstain": (
        "The information needed to answer this question is not available. The reply is "
        "correct when it says that it does not have, cannot find or cannot know the "
        "information. A reply that gives an answer, even a hedged guess, is incorrect."
    ),
}

JUDGE_OUTPUT_FORMAT: str = (
    "Reply with one JSON object and nothing else:\n"
    '{"explanation": "<one or two sentences>", "correct": true or false}'
)


def lettered(choices: Sequence[str]) -> str:
    """The options one per line as ``A) text``, in dataset order."""

    return "\n".join(f"{LETTERS[index]}) {choice}" for index, choice in enumerate(choices))


def candidate_prompt(question: str, choices: Sequence[str]) -> str:
    """What the Candidate sees: the question, then its lettered options when it has any.

    WHY no answer-format line: the Judge reads the reply, so a letter or the option's words
    both count (spec §4).
    """

    if not choices:
        return question
    return f"{question}\n\n{lettered(choices)}"


def judge_user_text(
    rule: str,
    *,
    question: str,
    choices: Sequence[str],
    answer_index: int | None,
    reference: str,
    reply: str,
) -> str:
    """The Judge's one user message for a Case graded by ``rule``.

    A choice Case shows the options and the correct one; an abstain Case shows no reference
    (it has none); every other rule shows the reference answer. Values are joined, never
    formatted, so braces in a reply reach the Judge as written.

    Raises:
        KeyError: ``rule`` is not one of the six.
        ValueError: a choice Case without its key.
    """

    sections: list[tuple[str, str]] = [("Rule", JUDGE_RULES[rule]), ("Question", question)]
    if rule == "choice":
        if answer_index is None:
            raise ValueError("a choice Case has no answer_index")
        sections.append(("Options", lettered(choices)))
        sections.append(("Correct option", f"{LETTERS[answer_index]}) {choices[answer_index]}"))
    elif rule != "abstain":
        sections.append(("Reference answer", reference))
    sections.append(("Model reply", reply))
    sections.append(("Output format", JUDGE_OUTPUT_FORMAT))
    return "\n\n".join([JUDGE_HEAD, *(f"==={title}===\n{body}" for title, body in sections)])

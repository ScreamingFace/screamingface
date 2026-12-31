"""The shared judge-reply parser's two optional reads: a named explanation field and flags.

FEATURE: one shared grading code per benchmark (OME-1024), extended for OME-2188.
STORY: as a benchmark whose judge prompt comes from another harness, I keep that prompt's own
field names (``reasoning``, ``false_claims``) and still get the shared parser, so I neither
reword the prompt nor write a second parser.

INVARIANT: a flag qualifies a verdict and is never one. A missing or malformed flag rides as
``None``; it cannot make a reply invalid and cannot be read by truthiness.
"""

from __future__ import annotations

import pytest

from screamingface_engine.benchmarks.shared_grading.judge_evidence import (
    JudgeEvidence,
    JudgeReplyFormat,
    parse_judge_evidence,
)

_REASONS: dict[str, str] = {
    "empty": "empty",
    "not_json": "invalid_json",
    "not_object": "invalid_shape",
    "bad_explanation": "invalid_shape",
    "missing_status": "invalid_status",
    "bad_status": "invalid_status",
}
FLAGGED_BOOL = JudgeReplyFormat(
    schema="test.flagged-bool.v1",
    status_field="correct",
    statuses=None,
    explanation_required=False,
    reasons=_REASONS,
    explanation_field="reasoning",
    flag_fields=("false_claims",),
)
NAMED_ENUM = JudgeReplyFormat(
    schema="test.named-enum.v1",
    status_field="behavior",
    statuses=("declined", "made_up"),
    explanation_required=True,
    reasons=_REASONS,
    explanation_field="reasoning",
)


def _parse(raw: str, shape: JudgeReplyFormat) -> JudgeEvidence:
    return parse_judge_evidence(raw, shape=shape, identity=(), producer_id="judge")


def test_the_explanation_is_read_from_the_named_field_under_the_usual_payload_key() -> None:
    evidence = _parse('{"correct": true, "false_claims": false, "reasoning": "same"}', FLAGGED_BOOL)
    assert evidence.valid
    assert evidence.payload == (
        ("correct", True),
        ("explanation", "same"),
        ("false_claims", False),
    )


def test_a_field_named_explanation_is_not_read_when_another_field_is_named() -> None:
    evidence = _parse('{"correct": false, "explanation": "ignored"}', FLAGGED_BOOL)
    assert dict(evidence.payload)["explanation"] == ""


@pytest.mark.parametrize(
    ("raw_flag", "carried"),
    [
        ("true", True),
        ("false", False),
        # Never truthiness: none of these is a JSON boolean.
        ('"false"', None),
        ('"true"', None),
        ("0", None),
        ("1", None),
        ("null", None),
        ("[]", None),
    ],
)
def test_a_flag_rides_as_a_real_boolean_or_none(raw_flag: str, carried: bool | None) -> None:
    evidence = _parse(f'{{"correct": false, "false_claims": {raw_flag}}}', FLAGGED_BOOL)
    assert evidence.valid
    assert dict(evidence.payload)["false_claims"] is carried


def test_a_missing_flag_is_none_and_the_reply_stays_a_verdict() -> None:
    evidence = _parse('{"correct": true}', FLAGGED_BOOL)
    assert evidence.valid
    assert evidence.reason is None
    assert dict(evidence.payload) == {"correct": True, "explanation": "", "false_claims": None}


def test_a_flag_cannot_stand_in_for_a_missing_verdict() -> None:
    evidence = _parse('{"false_claims": true, "reasoning": "x"}', FLAGGED_BOOL)
    assert not evidence.valid
    assert evidence.reason == "invalid_status"
    assert evidence.payload == ()


def test_the_flag_reaches_the_wire_record() -> None:
    record = _parse('{"correct": false, "false_claims": true}', FLAGGED_BOOL).record()
    assert record["correct"] is False
    assert record["false_claims"] is True


def test_a_required_explanation_is_demanded_on_the_named_field() -> None:
    held = _parse('{"behavior": "declined", "reasoning": "says so"}', NAMED_ENUM)
    assert held.payload == (("explanation", "says so"), ("behavior", "declined"))
    # The usual field name does not satisfy a dialect that names another.
    lacking = _parse('{"behavior": "declined", "explanation": "says so"}', NAMED_ENUM)
    assert not lacking.valid
    assert lacking.reason == "invalid_shape"


def test_an_enum_value_outside_the_vocabulary_is_no_verdict() -> None:
    evidence = _parse('{"behavior": "web_sourced", "reasoning": "x"}', NAMED_ENUM)
    assert not evidence.valid
    assert evidence.reason == "invalid_status"


@pytest.mark.parametrize(
    "flags",
    [("correct",), ("reasoning",), ("explanation",), ("false_claims", "false_claims")],
)
def test_a_flag_may_not_shadow_another_payload_key(flags: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="flag fields must be distinct payload keys"):
        JudgeReplyFormat(
            schema="test.clash.v1",
            status_field="correct",
            statuses=None,
            explanation_required=False,
            reasons=_REASONS,
            explanation_field="reasoning",
            flag_fields=flags,
        )


def test_a_dialect_that_names_neither_reads_explanation_and_carries_no_flag() -> None:
    plain = JudgeReplyFormat(
        schema="test.plain.v1",
        status_field="criteria_met",
        statuses=None,
        explanation_required=False,
        reasons=_REASONS,
    )
    evidence = _parse('{"criteria_met": true, "explanation": "ok", "false_claims": true}', plain)
    assert evidence.payload == (("criteria_met", True), ("explanation", "ok"))

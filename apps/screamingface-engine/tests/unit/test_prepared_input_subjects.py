"""The prepared input channel is core NATS request/reply: no stream may capture its subjects.

FEATURE: Unit 6 prepared Router inputs (C14). A runner's begin and its reads are answered once,
by one App, or not at all.
INVARIANT: were a stream's filter to match these subjects, JetStream would store every begin and
read, a grant included, and could deliver it again.
"""

from __future__ import annotations

import pytest

from screamingface_engine import subjects
from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    CandidateOutcomesStreamConfig,
)
from screamingface_engine.adapters.jetstream import EventsStreamConfig
from screamingface_engine.adapters.topic_claims_jetstream import TopicClaimsBucketConfig

CHANNEL = (subjects.PREPARED_INPUT_BEGIN_SUBJECT, subjects.PREPARED_INPUT_READ_SUBJECT)


def _matches(subject: str, pattern: str) -> bool:
    """NATS subject matching: ``*`` is one token, a final ``>`` is one or more."""
    tokens, wanted = subject.split("."), pattern.split(".")
    if wanted[-1] == ">":
        head = wanted[:-1]
        return len(tokens) > len(head) and all(
            w in ("*", t) for w, t in zip(head, tokens, strict=False)
        )
    return len(tokens) == len(wanted) and all(
        w in ("*", t) for w, t in zip(wanted, tokens, strict=True)
    )


def _stream_filters() -> list[str]:
    return [
        *EventsStreamConfig().subjects,
        f"{subjects.RUN_QUEUE_SUBJECT_PREFIX}.>",
        CandidateOutcomesStreamConfig().subject,
        f"$KV.{TopicClaimsBucketConfig().bucket}.>",
    ]


def test_the_channel_has_one_begin_and_one_read_subject() -> None:
    assert CHANNEL == ("url4.runinput.begin", "url4.runinput.read")
    assert all(s.startswith(f"{subjects.PREPARED_INPUT_SUBJECT_PREFIX}.") for s in CHANNEL)


@pytest.mark.parametrize("subject", CHANNEL)
def test_no_stream_captures_the_channel(subject: str) -> None:
    assert not any(_matches(subject, pattern) for pattern in _stream_filters())


def test_the_matcher_is_not_vacuous() -> None:
    assert _matches(subjects.subject_for("t"), "url4-cloud.*")
    assert _matches(subjects.RUN_QUEUE_SUBJECT, f"{subjects.RUN_QUEUE_SUBJECT_PREFIX}.>")
    assert _matches(subjects.PREPARED_INPUT_BEGIN_SUBJECT, "url4.>")
    assert not _matches("url4.runinput", "url4.runinput.>")

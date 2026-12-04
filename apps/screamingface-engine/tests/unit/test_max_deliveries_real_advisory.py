"""The max-deliveries advisory as a real broker publishes it (OME-2058, GitHub #2107).

FEATURE: a run the queue gave up on gets a named terminal failure.

NATS 2.10 publishes the advisory with `stream_seq` and `deliveries` and NO message body. The
handler therefore reads the queue message by its sequence to learn which run it was. The
exhausted message stays in the WorkQueue stream, so that read normally succeeds.
"""

import json
import logging
from typing import Any

import pytest

from screamingface_engine.adapters.max_deliveries import (
    MAX_DELIVERIES,
    MaxDeliveriesAdvisor,
    stream_seq_of_advisory,
)
from screamingface_engine.ports import QueueReadError
from screamingface_engine.runner_queue import encode_message
from url4.streaming.protocol import TerminatedEvent

LOGGER = "screamingface_engine.adapters.max_deliveries"


def _real_advisory(stream_seq: int = 7) -> bytes:
    """The payload nats-server 2.10.29 published in the 2026-12-03 measurement."""
    return json.dumps(
        {
            "type": "io.nats.jetstream.advisory.v1.max_deliver",
            "id": "9UX2S7Ms1bW2bwEWGlCL71",
            "timestamp": "2026-12-03T11:57:37.22204846Z",
            "stream": "url4-runq",
            "consumer": "url4-runners-0a",
            "stream_seq": stream_seq,
            "deliveries": 2,
        }
    ).encode("utf-8")


class _Publisher:
    def __init__(self) -> None:
        self.published: list[Any] = []

    async def last_frame(self, topic: str) -> Any:
        return None

    async def ensure_stream(self, topic: str) -> None:
        pass

    async def publish(self, topic: str, event: Any) -> None:
        self.published.append(event)

    async def flush(self) -> None:
        pass


def _advisor(read: Any) -> MaxDeliveriesAdvisor:
    advisor = MaxDeliveriesAdvisor("nats://localhost:4222")
    advisor._read_queue_message = read
    return advisor


def test_the_sequence_is_read_from_the_real_payload() -> None:
    assert stream_seq_of_advisory(_real_advisory(7)) == 7


@pytest.mark.parametrize(
    "payload",
    [b"not json", b"{}", b'{"stream_seq": "7"}', b'{"stream_seq": 0}', b'{"stream_seq": true}'],
)
def test_a_payload_without_a_usable_sequence_reads_none(payload: bytes) -> None:
    assert stream_seq_of_advisory(payload) is None


@pytest.mark.asyncio
async def test_a_real_advisory_fails_the_run_it_names(caplog: pytest.LogCaptureFixture) -> None:
    asked: list[int] = []

    async def read(seq: int) -> bytes | None:
        asked.append(seq)
        return encode_message("t-exhausted", "'hi'", 60)

    advisor, publisher = _advisor(read), _Publisher()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await advisor._handle(publisher, _real_advisory(7))

    assert asked == [7]
    assert len(publisher.published) == 1
    frame = publisher.published[0]
    assert isinstance(frame, TerminatedEvent)
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == MAX_DELIVERIES
    assert frame.subject == "t-exhausted"
    assert advisor.advisories_total == 1
    assert "t-exhausted" in caplog.text and "7" in caplog.text


@pytest.mark.asyncio
async def test_a_message_that_is_gone_fails_nothing_and_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def read(seq: int) -> bytes | None:
        return None

    advisor, publisher = _advisor(read), _Publisher()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await advisor._handle(publisher, _real_advisory(9))

    assert publisher.published == []
    assert advisor.advisories_total == 0
    assert "9" in caplog.text


@pytest.mark.asyncio
async def test_a_failed_read_fails_nothing_and_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def read(seq: int) -> bytes | None:
        raise QueueReadError("broker away")

    advisor, publisher = _advisor(read), _Publisher()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await advisor._handle(publisher, _real_advisory(11))

    assert publisher.published == []
    assert "11" in caplog.text


@pytest.mark.asyncio
async def test_an_unreadable_body_fails_nothing_and_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def read(seq: int) -> bytes | None:
        return b"not a queue message"

    advisor, publisher = _advisor(read), _Publisher()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await advisor._handle(publisher, _real_advisory(12))

    assert publisher.published == []
    assert "12" in caplog.text


@pytest.mark.asyncio
async def test_an_advisory_without_a_sequence_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def read(seq: int) -> bytes | None:
        raise AssertionError("no sequence, nothing to read")

    advisor, publisher = _advisor(read), _Publisher()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await advisor._handle(publisher, b"{}")

    assert publisher.published == []
    assert "max-deliveries advisory" in caplog.text

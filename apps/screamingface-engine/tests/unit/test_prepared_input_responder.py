"""The App's prepared Router input responder answers each begin and read once, over core NATS.

FEATURE: Unit 6 prepared Router inputs (C14). A worker's begin arrives on
`url4.runinput.begin` and a child's read on `url4.runinput.read`; every App replica subscribes
in one queue group, so each request reaches one of them.
INVARIANT: a request with a reply subject gets exactly one answer, a refusal when its handler
fails; one without a reply reaches no handler.
INVARIANT: a read's room is the connection's negotiated payload limit less the header headroom.
INVARIANT: the connection is closed, never drained, and a failed connection is retried.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from nats.errors import ConnectionClosedError

from screamingface_engine.adapters.prepared_input_nats import (
    HEADROOM_BYTES,
    QUEUE_GROUP,
    PreparedInputResponder,
)
from screamingface_engine.prepared_begin import BeginAnswer, decode_answer
from screamingface_engine.prepared_input_wire import STATUS_HEADER
from screamingface_engine.subjects import (
    PREPARED_INPUT_BEGIN_SUBJECT,
    PREPARED_INPUT_READ_SUBJECT,
)

pytestmark = pytest.mark.asyncio

MAX_PAYLOAD = 1024 * 1024


class _Msg:
    def __init__(self, data: bytes, reply: str) -> None:
        self.data, self.reply = data, reply


class _Sub:
    def __init__(self) -> None:
        self.inbox: asyncio.Queue[_Msg | None] = asyncio.Queue()

    @property
    def messages(self) -> AsyncIterator[_Msg]:
        return self._messages()

    async def _messages(self) -> AsyncIterator[_Msg]:
        while (msg := await self.inbox.get()) is not None:
            yield msg


class _Conn:
    def __init__(self) -> None:
        self.max_payload = MAX_PAYLOAD
        self.subs: dict[str, tuple[str, _Sub]] = {}
        self.sent: asyncio.Queue[tuple[str, bytes, dict[str, str] | None]] = asyncio.Queue()
        self.closed = 0
        self.fail_publish = False

    async def subscribe(self, subject: str, queue: str = "") -> _Sub:
        self.subs[subject] = (queue, _Sub())
        return self.subs[subject][1]

    async def publish(
        self, subject: str, payload: bytes = b"", reply: str = "", headers: Any = None
    ) -> None:
        if self.fail_publish:
            raise ConnectionClosedError
        self.sent.put_nowait((subject, payload, headers))

    async def close(self) -> None:
        self.closed += 1
        for _, sub in self.subs.values():
            sub.inbox.put_nowait(None)

    async def drain(self) -> None:
        raise AssertionError("the responder never drains")

    def deliver(self, subject: str, data: bytes, reply: str) -> None:
        self.subs[subject][1].inbox.put_nowait(_Msg(data, reply))


class _Handlers:
    def __init__(self) -> None:
        self.begins: list[tuple[bytes, str]] = []
        self.reads: list[tuple[bytes, int]] = []
        self.fail = False
        self.hold: asyncio.Event | None = None

    async def begin(self, body: bytes, reply: str) -> BeginAnswer:
        self.begins.append((body, reply))
        if self.fail:
            raise RuntimeError("store bug")
        return BeginAnswer(grant="v1.g.mac")

    async def read(self, body: bytes, room: int) -> tuple[str, bytes, float | None]:
        self.reads.append((body, room))
        if self.hold is not None:
            await self.hold.wait()
        if self.fail:
            raise RuntimeError("store bug")
        return "ok", b"bytes", None


class _Rig:
    def __init__(self, *, max_in_flight: int = 8) -> None:
        self.conn, self.handlers = _Conn(), _Handlers()
        self.connects = 0
        self.responder = PreparedInputResponder(
            "nats://unused",
            begin=self.handlers.begin,
            read=self.handlers.read,
            connect=self._connect,
            retry_delay_s=0.01,
            max_in_flight=max_in_flight,
        )
        self.task: asyncio.Task[None] | None = None

    async def _connect(self, url: str, **_: Any) -> _Conn:
        self.connects += 1
        return self.conn

    async def __aenter__(self) -> _Rig:
        self.task = asyncio.create_task(self.responder.run())
        async with asyncio.timeout(1):
            while len(self.conn.subs) < 2:
                await asyncio.sleep(0)
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self.task is not None
        self.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await self.task

    async def answer(self) -> tuple[str, bytes, dict[str, str] | None]:
        async with asyncio.timeout(1):
            return await self.conn.sent.get()


async def test_both_subjects_are_served_in_one_queue_group() -> None:
    async with _Rig() as rig:
        assert rig.conn.subs[PREPARED_INPUT_BEGIN_SUBJECT][0] == QUEUE_GROUP
        assert rig.conn.subs[PREPARED_INPUT_READ_SUBJECT][0] == QUEUE_GROUP


async def test_a_begin_is_answered_on_its_own_reply() -> None:
    async with _Rig() as rig:
        rig.conn.deliver(PREPARED_INPUT_BEGIN_SUBJECT, b"begin-body", "_INBOX.w.1")

        subject, payload, headers = await rig.answer()

    assert rig.handlers.begins == [(b"begin-body", "_INBOX.w.1")]
    assert subject == "_INBOX.w.1"
    assert decode_answer(payload) == BeginAnswer(grant="v1.g.mac")
    assert headers is None


async def test_a_read_is_answered_with_its_status_within_the_payload_limit() -> None:
    async with _Rig() as rig:
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"read-body", "_INBOX.c.1")

        subject, payload, headers = await rig.answer()

    assert rig.handlers.reads == [(b"read-body", MAX_PAYLOAD - HEADROOM_BYTES)]
    assert (subject, payload, headers) == ("_INBOX.c.1", b"bytes", {STATUS_HEADER: "ok"})


async def test_a_request_without_a_reply_reaches_no_handler() -> None:
    async with _Rig() as rig:
        rig.conn.deliver(PREPARED_INPUT_BEGIN_SUBJECT, b"begin-body", "")
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"read-body", "")
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"after", "_INBOX.c.2")

        subject, _, _ = await rig.answer()

    assert subject == "_INBOX.c.2"
    assert rig.handlers.begins == [] and [body for body, _ in rig.handlers.reads] == [b"after"]


async def test_a_failing_begin_is_answered_unavailable() -> None:
    async with _Rig() as rig:
        rig.handlers.fail = True
        rig.conn.deliver(PREPARED_INPUT_BEGIN_SUBJECT, b"begin-body", "_INBOX.w.1")

        _, payload, _ = await rig.answer()

    assert decode_answer(payload) == BeginAnswer(refusal="unavailable")


async def test_a_failing_read_is_answered_unavailable_with_no_bytes() -> None:
    async with _Rig() as rig:
        rig.handlers.fail = True
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"read-body", "_INBOX.c.1")

        _, payload, headers = await rig.answer()

    assert (payload, headers) == (b"", {STATUS_HEADER: "unavailable"})


async def test_a_failed_answer_does_not_stop_the_responder() -> None:
    async with _Rig() as rig:
        rig.conn.fail_publish = True
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"lost", "_INBOX.c.1")
        async with asyncio.timeout(1):
            while not rig.handlers.reads:
                await asyncio.sleep(0)
        rig.conn.fail_publish = False
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"next", "_INBOX.c.2")

        subject, _, _ = await rig.answer()

    assert subject == "_INBOX.c.2"


async def test_answers_in_flight_are_bounded() -> None:
    async with _Rig(max_in_flight=1) as rig:
        rig.handlers.hold = asyncio.Event()
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"first", "_INBOX.c.1")
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"second", "_INBOX.c.2")
        for _ in range(20):
            await asyncio.sleep(0)

        assert [body for body, _ in rig.handlers.reads] == [b"first"]
        rig.handlers.hold.set()
        answered = {(await rig.answer())[0], (await rig.answer())[0]}

    assert answered == {"_INBOX.c.1", "_INBOX.c.2"}


async def test_a_lost_connection_is_closed_and_served_again() -> None:
    async with _Rig() as rig:
        await rig.conn.close()
        async with asyncio.timeout(1):
            while rig.connects < 2:
                await asyncio.sleep(0.005)

    assert rig.conn.closed >= 2


async def test_a_failing_connect_is_retried() -> None:
    conn, calls = _Conn(), 0

    async def connect(url: str, **_: Any) -> _Conn:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("refused")
        return conn

    handlers = _Handlers()
    responder = PreparedInputResponder(
        "nats://unused",
        begin=handlers.begin,
        read=handlers.read,
        connect=connect,
        retry_delay_s=0.01,
    )
    task = asyncio.create_task(responder.run())
    async with asyncio.timeout(1):
        while len(conn.subs) < 2:
            await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert calls == 2 and conn.closed == 1


async def test_aclose_closes_the_connection() -> None:
    async with _Rig() as rig:
        await rig.responder.aclose()

        assert rig.conn.closed == 1

"""A NATS server small enough to misbehave on demand, for tests of what our client code does then.

WHY not a mock client: the behavior under test is nats-py's own (its reconnect buffer, its reply
map, its flush that swallows a cancel), so the real client runs, over a real socket. A real broker
cannot be told to lose one acknowledgement or to stop answering half way.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable

# What a handler answers a publish with: a reply body, a raw protocol line, or nothing at all.
Reply = bytes | None
Handler = Callable[[str, bytes], Reply]

ACCEPTED = b'{"stream": "stub", "seq": 1}'
NO_RESPONDERS = b"NATS/1.0 503\r\n\r\n"
_INFO = {"server_id": "stub", "version": "2.10.0", "max_payload": 1048576, "headers": True}


def accept(subject: str, payload: bytes) -> Reply:
    return ACCEPTED


class StubNats:
    """Speaks enough of the protocol for one publisher: INFO, PING, SUB, PUB and a reply."""

    def __init__(self) -> None:
        self.handler: Handler = accept
        self.published: list[tuple[str, bytes]] = []
        self.silent = False
        # Answers the last publish that wanted a reply, whenever the test calls it.
        self.answer_late: Callable[[bytes], None] = lambda body: None
        self._writers: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        return f"nats://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)

    async def stop(self) -> None:
        assert self._server is not None
        self._server.close()
        self.drop_connections()

    def drop_connections(self) -> None:
        for writer in tuple(self._writers):
            writer.close()

    def send_error(self, text: str) -> None:
        for writer in self._writers:
            writer.write(f"-ERR '{text}'\r\n".encode())

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        sids: dict[str, str] = {}
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError):
            if not self.silent:
                writer.write(b"INFO " + json.dumps(_INFO).encode() + b"\r\n")
            while line := await reader.readline():
                await self._answer(line.decode().split(), sids, reader, writer)
        self._writers.discard(writer)
        writer.close()

    async def _answer(
        self,
        words: list[str],
        sids: dict[str, str],
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        verb = words[0].upper() if words else ""
        if verb == "PING":
            writer.write(b"PONG\r\n")
        elif verb == "SUB":
            sids[words[1].removesuffix("*")] = words[-1]
        elif verb == "PUB":
            payload = (await reader.readexactly(int(words[-1]) + 2))[:-2]
            self.published.append((words[1], payload))
            reply = self.handler(words[1], payload)
            if len(words) == 4:
                inbox = words[2]
                self.answer_late = lambda body: writer.write(_message(inbox, sids, body))
                if reply is not None:
                    writer.write(_message(inbox, sids, reply))


def _message(inbox: str, sids: dict[str, str], body: bytes) -> bytes:
    sid = next(sid for prefix, sid in sids.items() if inbox.startswith(prefix))
    if body is NO_RESPONDERS:
        return f"HMSG {inbox} {sid} {len(body)} {len(body)}\r\n".encode() + body + b"\r\n"
    return f"MSG {inbox} {sid} {len(body)}\r\n".encode() + body + b"\r\n"


@contextlib.asynccontextmanager
async def stub_nats() -> AsyncIterator[StubNats]:
    stub = StubNats()
    await stub.start()
    try:
        yield stub
    finally:
        await stub.stop()

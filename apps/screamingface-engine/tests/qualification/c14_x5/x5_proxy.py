"""A NATS-frame-aware TCP fault proxy for the C14 X5 qualification (milestone zero).

FEATURE: C14 X5 claim-fault qualification — every client connection of a worker or a driver
runs through one of these, so a schedule can cut, freeze or drop one exact protocol frame.

The relay parses each direction into whole frames: a control line, plus the payload for
`PUB`, `HPUB`, `MSG` and `HMSG`, whose byte count is the last field of the control line.
INVARIANT: a frame is forwarded whole and unchanged, or dropped whole; bytes are never
reordered within a direction, so `pass` is byte-identical to a direct connection.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field

UP, DOWN = "up", "down"  # up: client to server; down: server to client
# WHY 4 KiB reads: frames of 4,095 to 4,097 bytes and up straddle a read, so the framing
# controls exercise a frame split across reads.
_READ = 4096
# Small payloads (a PubAck, an API reply) are kept in the log; large ones only by size.
_KEEP_PAYLOAD = 4096
_SIZED = {"PUB", "HPUB", "MSG", "HMSG"}
# Where the reply subject sits, by op and number of fields: `PUB subj reply n`,
# `HPUB subj reply h n`, `MSG subj sid reply n`, `HMSG subj sid reply h n`.
_REPLY_AT = {("PUB", 4): 2, ("HPUB", 5): 2, ("MSG", 5): 3, ("HMSG", 6): 3}


@dataclass(frozen=True)
class Frame:
    """One protocol frame as the proxy saw it; `at` is the event loop's clock."""

    direction: str
    conn: int
    op: str
    subject: str
    reply: str
    size: int
    payload: bytes
    at: float
    dropped: bool = False


def parse_control(line: bytes) -> tuple[str, str, str, int | None]:
    """(op, subject, reply, payload size or None) of one control line, without its CRLF."""
    parts = line.split()
    op = parts[0].decode().upper() if parts else ""
    if op not in _SIZED:
        return op, "", "", None
    reply_at = _REPLY_AT.get((op, len(parts)))
    reply = parts[reply_at].decode() if reply_at is not None else ""
    return op, parts[1].decode(), reply, int(parts[-1])


class FrameParser:
    """Splits one direction's byte stream into whole frames, however the reads cut it."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[bytes, str, str, str, int]]:
        """Each complete frame as (raw bytes, op, subject, reply, payload size)."""
        self._buf += data
        frames: list[tuple[bytes, str, str, str, int]] = []
        while (end := self._buf.find(b"\r\n")) >= 0:
            op, subject, reply, size = parse_control(bytes(self._buf[:end]))
            total = end + 2 + (0 if size is None else size + 2)
            if len(self._buf) < total:
                break
            frames.append((bytes(self._buf[:total]), op, subject, reply, size or 0))
            del self._buf[:total]
        return frames


Predicate = Callable[[Frame], bool]


@dataclass
class Match:
    """A frame with one of `ops` whose subject starts with `prefix`."""

    ops: frozenset[str]
    prefix: str

    def __call__(self, frame: Frame) -> bool:
        return frame.op in self.ops and frame.subject.startswith(self.prefix)


def client_hpub_to(prefix: str) -> Match:
    """A client publish with headers under `prefix`: a `RunQueue.publish` to its queue."""
    return Match(frozenset({"HPUB"}), prefix)


def client_ack_pub() -> Match:
    """A client's JetStream message ack (`PUB $JS.ACK.…`)."""
    return Match(frozenset({"PUB"}), "$JS.ACK.")


@dataclass
class PubAckOf:
    """The server's reply to the next client `HPUB` under `prefix`: that publish's PubAck.

    It sees every frame: the upward `HPUB` names the reply inbox, and the downward
    `MSG`/`HMSG` to that inbox is the match.
    """

    prefix: str
    inbox: str = ""

    def __call__(self, frame: Frame) -> bool:
        if not self.inbox and frame.direction == UP and client_hpub_to(self.prefix)(frame):
            self.inbox = frame.reply
        return frame.direction == DOWN and bool(self.inbox) and frame.subject == self.inbox


@dataclass
class Drop:
    """A one-shot rule: drop the next frame in `direction` that `predicate` matches."""

    direction: str
    predicate: Predicate
    fired: Frame | None = None


@dataclass(eq=False)
class _Conn:
    client: asyncio.StreamWriter
    server: asyncio.StreamWriter
    tasks: list[asyncio.Task[None]] = field(default_factory=list)

    def close(self) -> None:
        self.client.close()
        self.server.close()


class FaultProxy:
    """Relays `127.0.0.1:port` to the broker on `upstream_port`, with fault modes.

    Modes: `pass`; `cut()` closes every connection and the listener, so a new connect is
    refused; `freeze(UP|DOWN)` keeps accepting and relays nothing in that direction;
    `drop_next(direction, predicate)` drops exactly one matching frame. `heal()` returns to
    `pass`. Every frame is logged in `frames`.
    """

    def __init__(self, upstream_port: int, name: str) -> None:
        self.name = name
        self.port = 0
        self.mode = "pass"
        self.frames: list[Frame] = []
        self._upstream = upstream_port
        self._server: asyncio.Server | None = None
        self._conns: set[_Conn] = set()
        self._rules: list[Drop] = []
        self._open = {UP: asyncio.Event(), DOWN: asyncio.Event()}
        self._count = 0
        self._thaw()

    @property
    def url(self) -> str:
        return f"nats://127.0.0.1:{self.port}"

    async def start(self) -> None:
        """Listen; after a cut, on the same port, so clients reconnect to the same URL."""
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    def drop_next(self, direction: str, predicate: Predicate) -> Drop:
        rule = Drop(direction, predicate)
        self._rules.append(rule)
        return rule

    def freeze(self, direction: str) -> None:
        self.mode = f"freeze_{direction}"
        self._open[direction].clear()

    async def cut(self) -> None:
        self.mode = "cut"
        if self._server is not None:
            self._server.close()
            self._server = None
        for conn in list(self._conns):
            conn.close()

    async def heal(self) -> None:
        self._thaw()
        if self._server is None:
            await self.start()
        self.mode = "pass"

    async def close(self) -> None:
        await self.cut()
        tasks = [task for conn in self._conns for task in conn.tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def since(self, at: float, direction: str, op: str | None = None) -> list[Frame]:
        """The logged frames in `direction` (of `op`, when given) seen at or after `at`."""
        return [
            f for f in self.frames if f.at >= at and f.direction == direction and op in (None, f.op)
        ]

    def _thaw(self) -> None:
        for gate in self._open.values():
            gate.set()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self._upstream)
        except OSError:
            writer.close()
            return
        self._count += 1
        conn = _Conn(writer, up_writer)
        self._conns.add(conn)
        conn.tasks = [
            asyncio.create_task(self._pump(conn, self._count, reader, up_writer, UP)),
            asyncio.create_task(self._pump(conn, self._count, up_reader, writer, DOWN)),
        ]

    async def _pump(
        self,
        conn: _Conn,
        number: int,
        source: asyncio.StreamReader,
        sink: asyncio.StreamWriter,
        direction: str,
    ) -> None:
        parser = FrameParser()
        try:
            while data := await source.read(_READ):
                for raw, op, subject, reply, size in parser.feed(data):
                    await self._open[direction].wait()
                    if self._admit(direction, number, raw, (op, subject, reply, size)):
                        sink.write(raw)
                await sink.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            conn.close()
            self._conns.discard(conn)

    def _admit(
        self, direction: str, number: int, raw: bytes, head: tuple[str, str, str, int]
    ) -> bool:
        """Log the frame; whether it is forwarded (False: a drop rule took it)."""
        op, subject, reply, size = head
        body = raw[-(size + 2) : -2] if 0 < size <= _KEEP_PAYLOAD else b""
        now = asyncio.get_running_loop().time()
        frame = Frame(direction, number, op, subject, reply, size, body, now)
        # WHY every predicate sees every frame: a stateful one (PubAckOf) learns from the
        # other direction.
        hits = [rule for rule in self._rules if rule.predicate(frame)]
        rule = next((r for r in hits if r.direction == direction), None)
        if rule is not None:
            self._rules.remove(rule)
            frame = rule.fired = dataclasses.replace(frame, dropped=True)
        self.frames.append(frame)
        return rule is None

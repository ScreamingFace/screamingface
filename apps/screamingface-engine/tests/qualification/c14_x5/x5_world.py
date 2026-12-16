"""FEATURE: C14 X5 fault world. STORY: isolate schedules; INVARIANT: use broker time."""

from __future__ import annotations

import asyncio
import inspect
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from math import ceil

import nats
from nats.aio.client import DEFAULT_RECONNECT_TIME_WAIT, Client
from nats.js.api import RawStreamMsg, StorageType, StreamConfig
from x5_nats_server import NatsServer
from x5_pg_profiles import derived_exact_claim_age_s
from x5_proxy import FaultProxy

from screamingface_engine.runner_queue import (
    DEFAULT_ACK_WAIT_S,
    DEFAULT_DUPLICATE_WINDOW_S,
    RunQueue,
)
from screamingface_engine.worker.supervisor import derived_heartbeat_interval_s
from screamingface_engine.worker.topic_claim import DEFAULT_CLAIM_BUDGET_S


@dataclass(frozen=True)
class Profile:
    name: str
    duplicate_window_s: float = DEFAULT_DUPLICATE_WINDOW_S
    ack_wait_s: float = DEFAULT_ACK_WAIT_S
    topic_claim_budget_s: float = DEFAULT_CLAIM_BUDGET_S
    claims_max_age_s: float = field(default_factory=derived_exact_claim_age_s)

    @property
    def u2_cut_s(self) -> float:
        return self.duplicate_window_s + 0.5

    @property
    def heartbeat_interval_s(self) -> float:
        """Derived as production derives it, so a heartbeat never outlasts `ack_wait`."""
        return derived_heartbeat_interval_s(self.ack_wait_s)


PROFILES = {
    "exact": Profile("exact"),
    "scaled": Profile("scaled", 10.0, 6.0, 3.0, 120.0),  # WHY: 10 s fits reconnect budget.
}


def profile_from_env() -> Profile:
    return PROFILES[os.environ.get("URL4_CLOUD_X5_PROFILE", "scaled").lower()]


def seeds_from_env() -> list[int]:
    first, _, last = os.environ.get("URL4_CLOUD_X5_SEEDS", "1").partition("-")
    return list(range(int(first), int(last or first) + 1))


async def arm_reconnect(queue: RunQueue, url: str, profile: Profile) -> None:
    """Prime the fresh U2 queue only on EXACT; SCALED uses the default lazy dial."""
    if profile.name == "exact":
        # WHY: 30 s covers cut setup, driver re-send and the heal guard.
        wait = DEFAULT_RECONNECT_TIME_WAIT
        nc = await nats.connect(
            url,
            reconnect_time_wait=wait,
            max_reconnect_attempts=ceil((profile.u2_cut_s + 30) / wait),
        )
        queue._nc, queue._js = nc, nc.jetstream()


def _stored_at(msg: RawStreamMsg) -> datetime:
    if msg.time is None:
        raise AssertionError(f"no stored time on {msg.subject} #{msg.seq}")
    return msg.time


@dataclass
class World:
    server: NatsServer
    profile: Profile
    seed: int
    ns: str
    main: FaultProxy
    kv: FaultProxy
    bypass: Client
    queues: list[RunQueue] = field(default_factory=list)
    stream: str = field(init=False)
    prefix: str = field(init=False)
    clock: str = field(init=False)
    bucket: str = field(init=False)

    def __post_init__(self) -> None:
        self.stream, self.prefix = f"X5RUNQ_{self.ns}", f"x5.{self.ns}.runq"
        self.clock = f"X5CLOCK_{self.ns}"
        self.bucket = RunQueue("", subject_prefix=self.prefix).bucket_subject(None)

    def queue(self, url: str) -> RunQueue:
        queue = RunQueue(
            url,
            stream=self.stream,
            subject_prefix=self.prefix,
            duplicate_window_s=self.profile.duplicate_window_s,
            ack_wait_s=self.profile.ack_wait_s,
        )
        self.queues.append(queue)
        return queue

    async def server_now(self) -> datetime:
        """INVARIANT: read broker time from its stored timestamp, never this host."""
        ack = await self.bypass.jetstream().publish(f"x5.clock.{self.ns}", b"")
        return _stored_at(await self.bypass.jsm().get_msg(self.clock, seq=ack.seq))

    async def stored_count(self) -> int:
        return (await self.bypass.jsm().stream_info(self.stream)).state.messages

    async def stored_time(self) -> datetime:
        """The last queue copy's stored time, read before any pull (WorkQueue drops it on ack)."""
        return _stored_at(await self.bypass.jsm().get_last_msg(self.stream, self.bucket))

    async def wait_server_time(self, at: datetime, guard: Callable[[], bool]) -> None:
        """Poll broker time until it reaches `at`; `guard` must hold on every poll."""
        while await self.server_now() < at:
            if not guard():
                raise AssertionError("the guard failed while waiting on broker time")
            await asyncio.sleep(0.25)


async def wait_until(
    check: Callable[[], bool | Awaitable[bool]], deadline_s: float, step_s: float = 0.01
) -> bool:
    """Poll `check` (sync or async) until it holds or `deadline_s` passes; whether it held."""
    loop = asyncio.get_running_loop()
    end = loop.time() + deadline_s
    while True:
        held = check()
        if inspect.isawaitable(held):
            held = await held
        if held or loop.time() >= end:
            return bool(held)
        await asyncio.sleep(step_s)


@asynccontextmanager
async def world(server: NatsServer, profile: Profile, seed: int) -> AsyncIterator[World]:
    """A fresh namespace on the module's broker, with started proxies and the clock stream."""
    main, kv = FaultProxy(server.port, "main"), FaultProxy(server.port, "kv")
    await main.start()
    await kv.start()
    bypass = await nats.connect(server.url)
    w = World(server, profile, seed, f"s{seed}{uuid.uuid4().hex[:10]}", main, kv, bypass)
    clock = StreamConfig(
        name=w.clock, subjects=[f"x5.clock.{w.ns}"], storage=StorageType.MEMORY, max_msgs=1000
    )
    await bypass.jsm().add_stream(clock)
    try:
        yield w
    finally:
        for queue in w.queues:
            await queue.close()
        await main.close()
        await kv.close()
        await bypass.close()

"""FEATURE: C14 X5 fault qualification. STORY: trust schedules only after assumptions hold.
Opt in with `URL4_CLOUD_X5=1` and a pinned archive; choose scaled/exact and a seed range.
INVARIANT: unset, every test skips; set with no readable archive, the run fails, never skips.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import random
import stat
import subprocess
import sys
import tarfile
from asyncio.subprocess import Process
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import nats
import pytest
import x5_nats_server as pin
import x5_world
from nats.aio.client import Client
from x5_nats_server import BrokerPinError, NatsServer
from x5_proxy import DOWN, UP, PubAckOf, client_hpub_to
from x5_world import PROFILES, World, profile_from_env, seeds_from_env, wait_until, world

from screamingface_engine import child_protocol, job_env
from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.adapters.topic_claims_jetstream import (
    JetStreamTopicClaims,
    TopicClaimsBucketConfig,
)
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runner_queue import PublishOutcomeUnknown, RunQueue, encode_message
from screamingface_engine.topic_claims import decode_claim
from screamingface_engine.worker.loop import Worker
from screamingface_engine.worker.supervisor import DirectLauncher

_OPT_IN = os.environ.get("URL4_CLOUD_X5") == "1"
pytestmark = [pytest.mark.skipif(not _OPT_IN, reason="opt-in"), pytest.mark.asyncio]
PROFILE = profile_from_env() if _OPT_IN else PROFILES["scaled"]  # WHY: unset, nothing is parsed
SEEDS = seeds_from_env() if _OPT_IN else [1]
SYNTHETIC = ("linux", "amd64")  # the key synthetic archives are pinned under, on any host
MIB = 1024**2


@pytest.fixture(scope="module")
def archive() -> Path:
    path = Path(os.environ.get("URL4_CLOUD_X5_NATS_ARCHIVE", ""))
    if not path.is_file() or not os.access(path, os.R_OK):
        pytest.fail("URL4_CLOUD_X5=1 needs URL4_CLOUD_X5_NATS_ARCHIVE, the pinned release archive")
    return path


@pytest.fixture(scope="module")
def server(archive: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[NatsServer]:
    root = tmp_path_factory.mktemp("x5-broker")  # one broker per module; a namespace per test
    binary = pin.unpack_server(archive, root)
    pin.check_version(binary)
    broker = NatsServer(binary, root)
    broker.start()
    yield broker
    broker.wipe()


def _start(w: World, name: str, *, exclusive: bool = False) -> bytes:
    prefix = f"x5-{w.ns}" if exclusive else None
    return encode_message(f"x5-{w.ns}-{name}", "x5", 120, result_prefix=prefix, exclusive=exclusive)


async def test_m0_0a_the_pinned_release_runs_and_restarts(server: NatsServer) -> None:
    assert pin.check_version(server.binary) == f"nats-server: {pin.VERSION}"
    assert stat.S_IMODE(server.binary.stat().st_mode) == 0o755
    server.restart()
    nc = await nats.connect(server.url)
    version = nc.connected_server_version
    await nc.close()
    assert (version.major, version.minor, version.patch, version.prerelease) == (2, 10, 18, "")


@pytest.mark.parametrize("platform", ["this", "other"])
async def test_m0_0bc_a_tampered_or_foreign_archive_is_refused_before_any_parse(
    platform: str, archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = bytearray(archive.read_bytes())
    data[len(data) // 2] ^= 0x01 if platform == "this" else 0x00
    key = next(k for k in pin.ARCHIVE_SHA256 if (k == pin.platform_key()) == (platform == "this"))
    candidate, out = tmp_path / "candidate.tar.gz", tmp_path / "out"
    candidate.write_bytes(bytes(data))
    out.mkdir()
    monkeypatch.setattr(pin.tarfile, "open", Mock(side_effect=AssertionError("parsed unhashed")))
    with pytest.raises(BrokerPinError, match="sha256"):
        pin.unpack_server(candidate, out, key)
    assert list(out.iterdir()) == []


def _synthetic(path: Path, kind: str) -> Path:
    """A release-shaped archive whose binary member is `kind`; a README sits beside it."""
    name = pin.member_name(SYNTHETIC)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        readme = tarfile.TarInfo(f"{name.split('/')[0]}/README.md")
        readme.size = 2
        tar.addfile(readme, io.BytesIO(b"x\n"))
        info = tarfile.TarInfo(f"{name}-other" if kind == "missing" else name)
        if kind == "symlink":  # WHY: an in-archive target would expose README as the binary.
            info.type, info.linkname = tarfile.SYMTYPE, "README.md"
        elif kind == "dir":
            info.type = tarfile.DIRTYPE
        info.size = 4 if info.isfile() else 0
        tar.addfile(info, io.BytesIO(b"\x7fELF") if info.isfile() else None)
    path.write_bytes(buf.getvalue())
    return path


@pytest.mark.parametrize("kind", "regular missing symlink dir oversize exists swap".split())
async def test_m0_0d_only_one_regular_member_is_written(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _synthetic(tmp_path / f"{kind}.tar.gz", kind)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setitem(pin.ARCHIVE_SHA256, SYNTHETIC, digest)
    monkeypatch.setattr(pin, "_MAX_BINARY", 3 if kind == "oversize" else 4)  # 4: at the cap
    (out := tmp_path / "out").mkdir()
    if kind == "swap":  # the tar reader parses the hashed bytes, never the path reopened
        good, read = archive.read_bytes(), Path.read_bytes
        archive.write_bytes(b"not a tar")
        candidate = Mock(side_effect=[good, b"not a tar"])
        monkeypatch.setattr(Path, "read_bytes", lambda p: candidate() if p == archive else read(p))
    if kind in ("regular", "swap"):  # the positive control: the same path writes the member
        binary = pin.unpack_server(archive, out, SYNTHETIC)
        assert binary.read_bytes() == b"\x7fELF"
        assert stat.S_IMODE(binary.stat().st_mode) == 0o755
        assert list(out.iterdir()) == [binary]
        return
    if kind == "exists":  # `open("xb")`: a file already there is kept, never overwritten
        (out / "nats-server").write_bytes(b"keep")
    with pytest.raises(FileExistsError if kind == "exists" else BrokerPinError):
        pin.unpack_server(archive, out, SYNTHETIC)
    assert [p.read_bytes() for p in out.iterdir()] == ([b"keep"] if kind == "exists" else [])


@pytest.mark.parametrize("version", ["v2.10.18", "v2.10.17", "v2.10.180", "v2.10.18-beta.1", ""])
@pytest.mark.parametrize("code", [0, 1])  # the exact line from a failing binary is refused too
async def test_m0_0e_the_version_line_is_exact(version: str, code: int, tmp_path: Path) -> None:
    printed = f"nats-server: {version}" if version else ""
    stub = tmp_path / "nats-server"
    stub.write_text(f"#!/bin/sh\nprintf '%s\\n' '{printed}'\nexit {code}\n")
    stub.chmod(0o755)
    if version == pin.VERSION and not code:
        assert pin.check_version(stub) == printed
        return
    with pytest.raises((BrokerPinError, subprocess.CalledProcessError)):
        pin.check_version(stub)


async def test_m0_0f_each_supported_host_maps_to_one_pinned_archive() -> None:
    hosts = [("darwin", "x86_64"), ("darwin", "arm64"), ("linux", "amd64"), ("linux", "aarch64")]
    assert [pin.platform_key(*host) for host in hosts] == sorted(pin.ARCHIVE_SHA256)
    for host in [("win32", "AMD64"), ("linux", "riscv64")]:
        with pytest.raises(BrokerPinError):
            pin.platform_key(*host)


async def test_m0_0g_unset_skips_whatever_the_other_x5_settings_say() -> None:
    env = {k: v for k, v in os.environ.items() if k != "URL4_CLOUD_X5"}
    env |= {"URL4_CLOUD_X5_PROFILE": "bogus", "URL4_CLOUD_X5_SEEDS": "x"}  # neither is parsed
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:xdist", "-p", "no:cacheprovider"]
    run = subprocess.run([*argv, __file__], env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0 and " passed" not in run.stdout, run.stdout + run.stderr


async def test_m0_0h_the_exact_cut_has_a_finite_client_reconnect_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, queue, nc = "nats://offline", RunQueue(""), Client()
    dial = AsyncMock(return_value=nc)
    monkeypatch.setattr(nats, "connect", dial)
    await x5_world.arm_reconnect(queue, url, PROFILES["scaled"])
    dial.assert_not_awaited()
    await x5_world.arm_reconnect(queue, url, PROFILES["exact"])
    dial.assert_awaited_once_with(url, reconnect_time_wait=2, max_reconnect_attempts=76)
    assert queue._nc is nc and await queue._jetstream() is queue._js
    assert dial.await_count == 1


async def _lost(w: World, lost: str, stored: int) -> None:
    queue = w.queue(w.main.url)
    await queue.ensure_stream()
    rules = {
        "ack": (DOWN, PubAckOf(w.prefix)),
        "publish": (UP, client_hpub_to(w.prefix)),
        "elsewhere": (UP, client_hpub_to(f"x5.{w.ns}.elsewhere")),
    }
    rule = w.main.drop_next(*rules[lost]) if lost in rules else None
    message = _start(w, "lost")
    with pytest.raises(PublishOutcomeUnknown):
        await queue.publish(message)
    assert rule is not None and rule.fired is not None and await w.stored_count() == stored
    await queue.publish(message)
    assert await w.stored_count() == 1


@pytest.mark.parametrize(("lost", "stored"), [("ack", 1), ("publish", 0)])  # M0-1 and M0-2
@pytest.mark.parametrize("seed", SEEDS)
async def test_m0_1_2_a_lost_frame(server: NatsServer, seed: int, lost: str, stored: int) -> None:
    async with world(server, PROFILE, seed) as w:
        await _lost(w, lost, stored)


@pytest.mark.parametrize("lost", ["none", "elsewhere"])  # M0-6 (a) and (b)
@pytest.mark.parametrize("seed", SEEDS)
async def test_m0_6ab_an_idle_drop_loses_nothing(server: NatsServer, seed: int, lost: str) -> None:
    async with world(server, PROFILE, seed) as w:
        with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
            await _lost(w, lost, 1)
        assert await w.stored_count() == 1 and not any(f.dropped for f in w.main.frames)


@pytest.mark.parametrize("seed", SEEDS)
async def test_m0_6c_frames_round_trip_byte_identical(server: NatsServer, seed: int) -> None:
    rng = random.Random(seed)
    sizes = [(n, h) for n in (1, 4095, 4096, 4097, 65536, MIB) for h in (0, 1) if n < MIB or not h]
    sent = [(rng.randbytes(n), {"X5-Size": str(n)} if h else None) for n, h in sizes]
    async with world(server, PROFILE, seed) as w:
        subject = f"x5.{w.ns}.frames"
        async with await nats.connect(w.main.url) as pub, await nats.connect(w.kv.url) as sub:
            inbox = await sub.subscribe(subject)
            await sub.flush()
            for payload, headers in sent:
                await pub.publish(subject, payload, headers=headers)
            await pub.flush()
            received = [await inbox.next_msg(timeout=5) for _ in sent]
        assert [(msg.data, msg.headers) for msg in received] == sent
        expected = [(UP, "HPUB" if h else "PUB") for _, h in sent]
        expected += [(DOWN, "HMSG" if h else "MSG") for _, h in sent]
        frames = [*w.main.frames, *w.kv.frames]
        assert [(f.direction, f.op) for f in frames if f.subject == subject] == expected


async def _buffer_while_cut(w: World, queue: RunQueue, nc: Client, message: bytes) -> None:
    cut_at = asyncio.get_running_loop().time()
    await w.main.cut()
    assert await wait_until(lambda: nc.is_reconnecting, 5.0)
    base = nc.pending_data_size
    publish = asyncio.create_task(queue.publish(message))
    assert await wait_until(lambda: nc.pending_data_size > base, 1.0)
    assert w.main.since(cut_at, UP) == []
    with pytest.raises(PublishOutcomeUnknown):
        await publish
    assert nc.is_reconnecting


async def _u2_once(server: NatsServer, seed: int, lose=False) -> tuple[int, bool | None, int]:
    async with world(server, PROFILE, seed) as w:
        queue, message = w.queue(w.main.url), _start(w, "u2")
        await x5_world.arm_reconnect(queue, w.main.url, w.profile)
        await queue.publish(_start(w, "other"))  # stream declared, client connected
        nc = queue._nc
        assert isinstance(nc, Client) and nc.is_connected  # the seam guard
        await nc.flush()
        await _buffer_while_cut(w, queue, nc, message)
        await w.queue(server.url).publish(message)  # the driver's retry, not proxied
        assert await w.stored_count() == 2
        at = await w.stored_time() + timedelta(seconds=w.profile.u2_cut_s)
        await w.wait_server_time(at, lambda: nc.is_reconnecting and not nc.is_closed)
        healed_at = asyncio.get_running_loop().time()
        if lose:  # M0-6(d): the late HPUB's PubAck is lost on its way down
            w.main.drop_next(DOWN, PubAckOf(w.prefix))
        await w.main.heal()
        assert await wait_until(lambda: nc.is_connected, 9.0, 0.05)
        await nc.flush()
        late = [f for f in w.main.since(healed_at, UP, "HPUB") if f.subject == w.bucket]

        def acks() -> list[bytes]:  # the replies to those HPUBs that reached the client
            down = [f for f in w.main.since(healed_at, DOWN) if not f.dropped]
            return [f.payload for f in down if f.subject in {g.reply for g in late}]

        bound = 2 * w.profile.heartbeat_interval_s + 5  # a lost reply fails here; never data
        assert not late or await wait_until(lambda: bool(acks()), bound), "no late PubAck"
        duplicate = json.loads(acks()[0]).get("duplicate", False) if late else None
        return len(late), duplicate, await w.stored_count() - 1  # minus the other start


Once = Callable[[NatsServer, int], Awaitable[object]]


async def _across_seeds(label: str, once: Once, server: NatsServer) -> None:
    results = {seed: await once(server, seed) for seed in SEEDS}
    print(f"{label}[{PROFILE.name}]: {results}")
    assert len(set(results.values())) == 1, results


async def test_m0_3_u2_the_reconnect_buffer_is_measured(server: NatsServer) -> None:
    await _across_seeds("U2 (late HPUBs, late PubAck duplicate, copies stored)", _u2_once, server)


async def test_m0_6d_a_lost_late_puback_fails_the_run(server: NatsServer) -> None:
    with pytest.raises(AssertionError, match="no late PubAck"):
        await _u2_once(server, SEEDS[0], lose=True)


async def _timestamp_once(server: NatsServer, seed: int) -> str:
    async with world(server, PROFILE, seed) as w:
        probes = [await w.server_now() for _ in range(100)]
        assert probes == sorted(probes)
        queue = w.queue(server.url)
        await queue.publish(_start(w, "clock"))
        stored = await w.stored_time()  # read before any pull
        await w.wait_server_time(stored + timedelta(seconds=2), lambda: True)
        [msg] = await queue.pull(1, timeout_s=5)
        stamped = msg.metadata.timestamp
        await msg.ack()
        if stamped is not None and abs(stamped - stored) < timedelta(milliseconds=1):
            return "stored time"
        late = stamped is not None and stamped >= stored + timedelta(seconds=2)
        return "delivery time" if late else f"neither: {stamped} vs {stored}"


async def test_m0_4_the_broker_clock_and_a_pulls_timestamp(server: NatsServer) -> None:
    await _across_seeds("M0-4 a pulled copy's metadata.timestamp is", _timestamp_once, server)


@dataclass
class _Launcher:
    envs: list[dict[str, str]] = field(default_factory=list)

    async def launch(self, env: Mapping[str, str], *, io_budget: Callable[[], int]) -> Process:
        self.envs.append(dict(env))
        return await asyncio.create_subprocess_exec("true")

    async def settlement(self, proc: object) -> child_protocol.Settled:
        return child_protocol.Settled("succeeded", None, Decimal(0))


class _Outcomes(InMemoryCandidateOutcomeStream):
    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[str, CandidateOutcome]] = []

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        self.seen.append((topic, outcome))
        await super().publish(topic, outcome)


@asynccontextmanager
async def _running_worker(w: World, outcomes: _Outcomes, launcher: _Launcher) -> AsyncIterator[str]:
    config = TopicClaimsBucketConfig(f"x5claims_{w.ns}", w.profile.claims_max_age_s)
    claims = JetStreamTopicClaims(w.kv.url, config=config)
    await claims.ensure_bucket()
    publisher = JetStreamPublisher(w.main.url, writer="supervisor")
    await publisher.declare_events_stream()
    control = await nats.connect(w.main.url)
    worker = Worker(
        queue=w.queue(w.main.url),
        publisher=publisher,
        slots=1,
        drain_grace_s=1.0,
        io_capacity=4,
        memory_budget_bytes=MIB * 1024,
        spawn=asyncio.create_subprocess_exec,
        control=control,
        pull_timeout_s=0.5,
        heartbeat_interval_s=w.profile.heartbeat_interval_s,
        outcomes=outcomes,
        claims=claims,
        topic_claim_budget_s=w.profile.topic_claim_budget_s,
    )
    assert isinstance(worker._supervisor._launcher, DirectLauncher)  # the seam guard
    worker._supervisor._launcher = launcher
    running = asyncio.create_task(worker.run())
    try:
        yield worker._worker_id
    finally:
        worker._draining.set()
        await asyncio.wait_for(running, 15.0)
        for close in (control.close, claims.close, publisher.close):
            await close()


@pytest.mark.parametrize("seed", SEEDS)
async def test_m0_5_one_worker_runs_an_exclusive_start(server: NatsServer, seed: int) -> None:
    outcomes, launcher = _Outcomes(), _Launcher()
    async with world(server, PROFILE, seed) as w:
        message = _start(w, "smoke", exclusive=True)
        topic = json.loads(message)[job_env.TOPIC]
        async with _running_worker(w, outcomes, launcher) as worker_id:
            await w.queue(server.url).publish(message)
            assert await wait_until(lambda: bool(outcomes.seen), 15.0, 0.05)
            assert await wait_until(lambda: _drained(w), 10.0, 0.1)
        # WHY recomputed here: an independent read of the claim key, not the adapter's own.
        kv = await w.bypass.jetstream().key_value(f"x5claims_{w.ns}")
        entry = await kv.get(hashlib.sha256(topic.encode()).hexdigest())
        claim = decode_claim(entry.value or b"", entry.revision or 0)
        assert (claim.holder, claim.finished) == (worker_id, True)
        assert [env[job_env.EXCLUSIVE] for env in launcher.envs] == ["1"]
        assert outcomes.seen == [(topic, CandidateOutcome("succeeded", None, Decimal(0)))]


async def _drained(w: World) -> bool:
    return await w.stored_count() == 0

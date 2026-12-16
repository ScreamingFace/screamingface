"""FEATURE: C14 broker-free C1-C5 parity controls and structural guards for the PostgreSQL files.

STORY: as an engineer qualifying the generalized C14 schema, every new qualification file obeys
its exact line and import boundary, the production 120 s start window and derived 608,400 s EXACT
claim age hold under negative controls, queue sequences never become authority, a GET settles
only by its durable kind, and the start-window gate precedes the C14 fence in memory and on PG.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import x5_pg_bootstrap
import x5_pg_profiles
import x5_worker
import x5_world
from x5_fence_protocol import WorldFactory
from x5_worker import NOW, TOPIC, Delivery, Message, assert_settled_once, peer, start

from screamingface_engine import job_env
from screamingface_engine.adapters.jetstream import EventsStreamConfig
from screamingface_engine.adapters.memory import InMemoryTopicClaims
from screamingface_engine.adapters.topic_claims_jetstream import TopicClaimsBucketConfig
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.config import Settings
from screamingface_engine.runner_queue import DEFAULT_ACK_WAIT_S, decode_message, encode_message
from screamingface_engine.worker.supervisor import QUEUE_EXPIRED, WORKER_LOST

pytest_plugins = ["x5_pg_plugin"]

HERE = Path(__file__).parent
ENGINE_ROOT = HERE.parents[2]
URL4_SRC = ENGINE_ROOT.parents[1] / "packages" / "url4" / "src"

NEW_FILE_CAPS: dict[str, int] = {
    "x5_fence_protocol.py": 120,
    "x5_c14_schema.sql": 405,
    "x5_c14_writers.sql": 74,
    "x5_pg_bootstrap.py": 220,
    "x5_pg_profiles.py": 190,
    "x5_pg_decisions.py": 400,
    "x5_pg_fence.py": 350,
    "x5_pg_plugin.py": 120,
    "test_x5_ma1_controls.py": 350,
}
COMBINED_NEW_CAP = 2_229
DIRECT_FORBIDDEN = frozenset({"asyncpg", "nats", "testcontainers"})
TRANSITIVE_FORBIDDEN = frozenset({"asyncpg", "testcontainers", "x4_world"})
_S = x5_pg_bootstrap.SCHEMA_NAME
DURABLE_GET_SQL = (  # INVARIANT: a GET is settled by these durable facts, never by its local ACK
    f"SELECT ARRAY[a.terminal_kind,f.terminal_reason,(SELECT COUNT(*) FROM {_S}.stop_obligations"
    f" o WHERE o.admission_id=$1)::text] FROM {_S}.admission_decisions a JOIN {_S}.claim_fences f"
    " USING (admission_id) WHERE admission_id=$1"
)


def _direct_imports(source: str) -> set[str]:
    tree = ast.parse(source)
    names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    names |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    return {name.split(".", 1)[0] for name in names}


def _transitive_loaded(module_name: str, extra_path: Path | None = None) -> list[str]:
    search = [str(HERE), str(ENGINE_ROOT / "src"), str(URL4_SRC)]
    if extra_path is not None:
        search.insert(0, str(extra_path))
    probe = (
        "import importlib, json, sys; "
        f"importlib.import_module({module_name!r}); "
        f"forb = {sorted(TRANSITIVE_FORBIDDEN)!r}; "
        "print(json.dumps(sorted(n for n in sys.modules "
        "if any(n == r or n.startswith(r + '.') for r in forb))))"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(search)}
    result = subprocess.run(
        [sys.executable, "-c", probe],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return list(json.loads(result.stdout.strip().splitlines()[-1]))


def test_ma1_new_files_and_exact_line_caps() -> None:
    """INVARIANT: every new qualification file obeys its per-file cap, uniqueness, and SQL seal."""
    tests_root = HERE.parents[1]
    assert not (HERE / "conftest.py").exists()
    assert list(HERE.parent.rglob("__init__.py")) == []
    counts = {
        name: len((HERE / name).read_text(encoding="utf-8").splitlines()) for name in NEW_FILE_CAPS
    }
    for name, cap in NEW_FILE_CAPS.items():
        assert counts[name] <= cap, f"{name}: {counts[name]} > {cap}"
        assert len(list(tests_root.rglob(name))) == 1, name
        if name.endswith(".py"):
            assert name.startswith(("x5_", "test_x5_")), name
    assert sum(counts.values()) <= COMBINED_NEW_CAP
    bundle = x5_pg_bootstrap.load_sql_bundle(HERE)
    assert "OLD.id <> NEW.id" in bundle.schema_sql.split("$guard_generation_identity$")[1]
    assert bundle.schema_sha256.startswith("febeaeea76f1")
    assert bundle.writers_sha256.startswith("98e18f9616a7")
    assert bundle.combined_literal_sha256 == (
        "e8fa438ed034a0f56d75fc238b98f866e8c1833780005bcbc6fd89434f4005dd"
    )


def test_protocol_and_helpers_direct_and_transitive_import_guards(tmp_path: Path) -> None:
    """INVARIANT: direct guard excludes asyncpg/nats/testcontainers; transitive checks DB/docker."""
    planted = _direct_imports("import asyncpg\nimport nats\nimport testcontainers\n")
    assert planted == set(DIRECT_FORBIDDEN)
    for filename in ("x5_fence_protocol.py", "x5_worker.py", "x5_child.py"):
        assert _direct_imports((HERE / filename).read_text(encoding="utf-8")).isdisjoint(
            DIRECT_FORBIDDEN
        ), filename

    (tmp_path / "x5_bad_probe.py").write_text("import asyncpg\n", encoding="utf-8")
    assert "asyncpg" in _transitive_loaded("x5_bad_probe", extra_path=tmp_path)

    for mod in ("x5_fence_protocol", "x5_worker", "x5_child"):
        assert _transitive_loaded(mod) == [], mod


def _encode_from_admission(deadline_at: datetime | None) -> bytes:
    win = x5_pg_profiles.FIXTURE_START_WINDOW_S
    return encode_message(TOPIC, "'x5'", win, exclusive=True, deadline_at=deadline_at)


def test_c1_cross_kind_deadline_and_get_slot_zero() -> None:
    """C1: Run admission propagates its detached deadline to the queue; GET carries none/slot 0."""
    deadline = NOW + timedelta(hours=6)
    run_env = decode_message(_encode_from_admission(deadline))
    get_env = decode_message(_encode_from_admission(None))
    assert job_env.deadline_at_from_env(run_env) == deadline
    assert job_env.deadline_at_from_env(get_env) is None
    x5_pg_profiles.validate_slot("run", 0)
    x5_pg_profiles.validate_slot("run", 2)
    x5_pg_profiles.validate_slot("get", 0)
    with pytest.raises(ValueError, match="slot_index=0"):
        x5_pg_profiles.validate_slot("get", 1)


@pytest.mark.asyncio
async def test_c1_cross_kind_pg_fence_and_get_slot_zero_pg(pg_fence_factory: Any) -> None:
    """C1 on PG: stored deadline round-trips via codec (QueueRunner outside M2); shared holds."""
    fence = await pg_fence_factory()
    deadline = NOW + timedelta(hours=6)
    run_id = f"run-{uuid4().hex[:12]}"
    run_adm, run_cap = await fence.admit_run(
        run_id=run_id, slot_index=0, detached=True, deadline_at=deadline
    )
    get_adm, get_cap = await fence.admit_get(topic=f"get-{uuid4().hex[:24]}")

    stored_deadline = await fence.read_run_deadline(run_id)
    assert stored_deadline == deadline
    assert await fence.read_admission_kind(get_adm) == ("get", None)
    # Admission-to-queue parity: Run encodes stored deadline; GET encodes none.
    run_raw = _encode_from_admission(stored_deadline)
    get_raw = _encode_from_admission(None)
    assert job_env.deadline_at_from_env(decode_message(run_raw)) == deadline
    assert job_env.deadline_at_from_env(decode_message(get_raw)) is None

    # Shared hold ledger (`input_holds`) and shared PG claim fence.
    run_holds = await fence.read_input_holds(run_adm)
    get_holds = await fence.read_input_holds(get_adm)
    assert len(run_holds) == len(get_holds) == 1
    assert run_holds[0][0] == get_holds[0][0] == "definition"
    assert run_holds[0][1] == get_holds[0][1]

    run_grant = await fence.begin(run_cap, uuid4(), "w1")
    get_grant = await fence.begin(get_cap, uuid4(), "w1")
    assert hasattr(run_grant, "epoch") and run_grant.epoch == 1
    assert hasattr(get_grant, "epoch") and get_grant.epoch == 1
    assert await fence.read_grant_count(run_adm, 0) == 1
    assert await fence.read_grant_count(get_adm, 0) == 1

    with pytest.raises(Exception, match="get_single_slot_zero|slot_index=0"):
        await fence.insert_raw_slot(get_adm, "get", 1)


def _delivery_with_seq(raw: bytes, queue_seq: int | None) -> Delivery:
    msg = Message(raw, deliveries=1)
    meta = SimpleNamespace(
        timestamp=datetime.now(UTC), num_delivered=1, sequence=SimpleNamespace(stream=queue_seq)
    )
    return Delivery(msg, raw, meta)


class GetOutcomes(x5_worker.Outcomes):
    """A GET's outcome stream: its own status, not the shared "settled", is the durable kind."""

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        await super(x5_worker.Outcomes, self).publish(topic, outcome)  # WHY: the memory stream
        self.seen.append((topic, outcome))
        await self.fence.terminal(self.admission_id, self.slot_index, outcome.status)


async def _drive_c2_delivery(
    w: Any, worker_name: str, queue_seq: int | None, *, leak_sequence: bool = False
) -> tuple[Any, ...]:
    d = _delivery_with_seq(start(), queue_seq)
    w.log.messages.append(d.message)
    seq = getattr(getattr(d.metadata, "sequence", None), "stream", None)
    if leak_sequence and seq is not None:
        # Planted worker-side leak: only triggers when delivery.metadata.sequence.stream is set.
        await w.fence.begin(w.capability, uuid4(), f"seq-leak-{seq}")
    await peer(w, worker_name).supervise(d)
    assert d.acked
    ep = await w.fence.read_epoch_high_water(w.admission_id, w.slot_index)
    gc = await w.fence.read_grant_count(w.admission_id, w.slot_index)
    holds = (
        await w.fence.read_input_holds(w.admission_id)
        if hasattr(w.fence, "read_input_holds")
        else None
    )
    return (w.admission_id, ep, gc, tuple(w.stream.terminals), bool(w.log.remaining()), holds)


@pytest.mark.asyncio
async def test_c2_queue_sequence_is_never_authority(m2_world: WorldFactory) -> None:
    """C2 (worker-side metadata; App-side PubAck sequence outside M2): seq=None vs 42 invariant."""
    w_same = await m2_world()
    snap_unknown = await _drive_c2_delivery(w_same, "w1", None)
    snap_dup_ack = await _drive_c2_delivery(w_same, "w2", 42)
    assert snap_unknown == snap_dup_ack
    assert snap_unknown[1:5] == (1, 1, (("succeeded", None),), False)

    w_acked = await m2_world()
    snap_direct_ack = await _drive_c2_delivery(w_acked, "w1", 42)
    assert snap_unknown[1:5] == snap_direct_ack[1:5]

    # Sequence-dependent negative control: silent for seq=None, breaks invariance for seq=42.
    w_leak_none = await m2_world()
    snap_leak_none = await _drive_c2_delivery(w_leak_none, "w1", None, leak_sequence=True)
    assert snap_leak_none[1:5] == snap_unknown[1:5]

    w_leak_seq = await m2_world()
    snap_leak_seq = await _drive_c2_delivery(w_leak_seq, "w1", 42, leak_sequence=True)
    with pytest.raises(AssertionError):
        assert snap_leak_none[1:5] == snap_leak_seq[1:5]


@pytest.mark.asyncio
async def test_c2_queue_sequence_non_authority_pg(pg_fence_factory: Any) -> None:
    """C2 on PG (GET, worker-side metadata): real Worker routes seq=None then seq=42."""
    fence = await pg_fence_factory()
    adm, cap = await fence.admit_get(topic=f"c2-{uuid4().hex[:24]}")
    holds_initial = await fence.read_input_holds(adm)
    assert len(holds_initial) == 1
    out = GetOutcomes(fence, admission_id=adm, slot_index=0)
    claims = InMemoryTopicClaims(max_age_s=x5_worker.DEFAULT_CLAIMS_MAX_AGE_S)
    w_get = x5_worker.World(fence, cap, x5_worker.RunStream(), out, claims, adm, 0)
    snap_unknown = await _drive_c2_delivery(w_get, "w1", None)
    snap_dup_ack = await _drive_c2_delivery(w_get, "w2", 42)
    assert snap_unknown == snap_dup_ack
    assert snap_unknown[1:5] == (1, 1, (("succeeded", None),), False)
    assert snap_unknown[5] == holds_initial
    # WHY: the ACK above cannot see a missing, rolled-back or wrong durable GET settlement.
    assert await fence._val(DURABLE_GET_SQL, UUID(adm)) == ["succeeded", "succeeded", "0"]
    seed, gid, t = x5_pg_bootstrap._SEED_SQL, uuid4(), f"{x5_pg_bootstrap.SCHEMA_NAME}.generations"
    lk = await fence._val(seed["lkey"], f"p:{gid}", "question", dg := "sha256:" + "0" * 64)
    await fence._val(seed["gen"], gid, lk, 1, f"p:{gid}", "question", dg, 1, b"x", NOW, NOW)
    with pytest.raises(Exception, match="immutable generation identity"):  # WHY: no FK refs
        await fence._val(f"UPDATE {t} SET id=$2 WHERE id=$1", gid, uuid4())
    assert await fence._val(f"UPDATE {t} SET active_holds=0 WHERE id=$1 RETURNING 1", gid) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("deliveries", "expected_code"),
    [(1, QUEUE_EXPIRED), (2, WORKER_LOST)],
    ids=["first_delivery_queue_expired", "redelivery_worker_lost"],
)
async def test_c3_transport_start_window_precedes_c14_fence(
    m2_world: WorldFactory, deliveries: int, expected_code: str
) -> None:
    """C3: an outside-window delivery settles in the worker with zero C14 fence rows."""
    w = await m2_world()
    worker_peer = peer(w, "w1")
    raw = start()
    msg = Message(raw, deliveries=deliveries)
    stale_ts = datetime.now(UTC) - timedelta(seconds=x5_pg_profiles.FIXTURE_START_WINDOW_S + 30)
    delivery = Delivery(msg, raw, SimpleNamespace(timestamp=stale_ts, num_delivered=deliveries))

    await worker_peer.supervise(delivery)

    assert worker_peer.launcher.launches == 0
    assert delivery.acked
    assert_settled_once(w, "failed", expected_code)
    assert await w.fence.read_grant_count(w.admission_id, w.slot_index) == 0
    rows = await w.fence.read_rows(w.admission_id, w.slot_index)
    assert [r for r in rows if r.operation != "terminal"] == []


def test_c4_shared_start_window_120s_parity() -> None:
    """C4: broker-free start() matches the shared 120 s fixture start window."""
    decoded = decode_message(start())
    assert int(decoded[job_env.JOB_DEADLINE_S]) == x5_pg_profiles.FIXTURE_START_WINDOW_S == 120


def test_c5_exact_claim_age_derived_from_production() -> None:
    """C5: EXACT claim age tracks the production derivation; 86,400 s is rejected."""
    settings = Settings()
    expected = TopicClaimsBucketConfig.for_events(
        EventsStreamConfig(max_age_s=settings.events_max_age_s),
        longest_run_s=settings.run_detached_deadline_max_s,
    ).max_age_s
    assert expected == 608_400.0
    assert x5_pg_profiles.derived_exact_claim_age_s() == expected
    assert x5_worker.DEFAULT_CLAIMS_MAX_AGE_S == expected
    assert x5_world.PROFILES["exact"].claims_max_age_s == expected
    assert x5_pg_profiles.build_profiles()["exact"].ack_wait_s == DEFAULT_ACK_WAIT_S
    assert x5_world.PROFILES["scaled"].name == "scaled"
    assert x5_world.PROFILES["scaled"].claims_max_age_s == 120.0

    stale_exact = x5_pg_profiles.CandidateProfile("exact", 120, 86_400.0, 120.0, 30.0, 5.0)
    with pytest.raises(ValueError, match="below derived"):
        x5_pg_profiles.validate_profile_claim_age(
            stale_exact,
            events_max_age_s=settings.events_max_age_s,
            longest_run_s=settings.run_detached_deadline_max_s,
        )
    x5_pg_profiles.validate_profile_claim_age(
        x5_pg_profiles.build_profiles(
            events_max_age_s=settings.events_max_age_s,
            longest_run_s=settings.run_detached_deadline_max_s,
        )["exact"],
        events_max_age_s=settings.events_max_age_s,
        longest_run_s=settings.run_detached_deadline_max_s,
    )
    want_digest = f"sha256:{hashlib.sha256(b'bytes').hexdigest()}"
    assert x5_pg_profiles.canonical_sha256(b"bytes") == want_digest

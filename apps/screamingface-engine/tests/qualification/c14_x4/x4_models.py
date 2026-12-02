from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from x4_protocol import ClaimGrant, PreparedKind


@dataclass(frozen=True, slots=True)
class PrepareRequest:
    principal: str
    kind: PreparedKind
    payload: bytes

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.payload).hexdigest()


@dataclass(frozen=True, slots=True)
class PreparedReceipt:
    principal: str
    kind: PreparedKind
    digest: str
    size: int
    base_expiry: datetime
    generation_id: str
    generation_no: int
    shard: int


@dataclass(frozen=True, slots=True)
class AcceptedInput:
    router_binding: str
    kind: PreparedKind
    digest: str
    size: int
    generation_id: str

    @classmethod
    def from_receipt(cls, router_binding: str, receipt: PreparedReceipt) -> AcceptedInput:
        return cls(
            router_binding,
            receipt.kind,
            receipt.digest,
            receipt.size,
            receipt.generation_id,
        )


@dataclass(frozen=True, slots=True)
class AcceptanceRequest:
    run_id: str
    owner: str
    client_key: str
    benchmark: str
    candidate_name: str
    inputs: tuple[AcceptedInput, ...]

    @property
    def fingerprint(self) -> str:
        value: dict[str, Any] = {
            "owner": self.owner,
            "client_key": self.client_key,
            "benchmark": self.benchmark,
            "candidate_name": self.candidate_name,
            "inputs": [
                {
                    "router_binding": item.router_binding,
                    "kind": item.kind,
                    "digest": item.digest,
                    "size": item.size,
                    "generation_id": item.generation_id,
                }
                for item in self.inputs
            ],
        }
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class BindingReceipt:
    router_binding: str
    kind: PreparedKind
    generation_id: str
    digest: str
    size: int


@dataclass(frozen=True, slots=True)
class HoldReceipt:
    generation_id: str
    hold_until: datetime


@dataclass(frozen=True, slots=True)
class AcceptanceReceipt:
    run_id: str
    candidate: int
    t0: datetime
    t_read: datetime
    t_cleanup: datetime
    horizon_version: int
    bindings: tuple[BindingReceipt, ...]
    holds: tuple[HoldReceipt, ...]
    epoch: int


@dataclass(frozen=True, slots=True)
class ShardCap:
    shard: int
    objects: int
    bytes: int


@dataclass(frozen=True, slots=True)
class QuotaPolicy:
    objects: int = 256
    bytes: int = 16 * 1024 * 1024

    def shard_caps(self) -> tuple[ShardCap, ...]:
        if self.objects < 16:
            raise ValueError("positive X4 policies require at least 16 objects")
        object_base, object_remainder = divmod(self.objects, 16)
        byte_base, byte_remainder = divmod(self.bytes, 16)
        return tuple(
            ShardCap(
                shard,
                object_base + (shard < object_remainder),
                byte_base + (shard < byte_remainder),
            )
            for shard in range(16)
        )


@dataclass(frozen=True, slots=True)
class TransactionReceipt:
    operation: str
    attempt: int
    backend_pid: int
    isolation: str


@dataclass(slots=True)
class RepositoryMetrics:
    acquire_ms: list[float] = field(default_factory=list)
    transaction_ms: list[float] = field(default_factory=list)
    lock_ms: list[float] = field(default_factory=list)
    retries: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DatabaseBackup:
    method: str
    data: bytes
    duration_ms: float


@dataclass(frozen=True, slots=True)
class DatabaseRestore:
    method: str
    duration_ms: float


@dataclass(frozen=True, slots=True)
class RestoreReceipt:
    method: str
    duration_ms: float
    current_epoch: int
    epoch_high_water: int
    current_claim_id: None


@dataclass(frozen=True, slots=True)
class PendingGrant:
    grant: ClaimGrant
    fingerprint: str
    event_id: str
    event_data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RestoreOracleState:
    control: str
    current_epoch: int
    high_water: int
    retired_key_verified: bool
    retired_key_can_mint: bool


@dataclass(frozen=True, slots=True)
class RecoveryPolicy:
    require_retired_key: bool = True
    epoch_increment: int = 1
    include_journal_high_water: bool = True
    reuse_retired_key: bool = False


class RetryClass(Enum):
    SERIALIZATION = (True, "40001")
    DEADLOCK = (True, "40P01")
    NAMED_RACE = (True, "23505-named")
    RUNS_RACE = (True, "23505-runs")
    DEFECT = (False, "defect")

    def __init__(self, retryable: bool, metric: str) -> None:
        self.retryable = retryable
        self.metric = metric


class FakePostgresError(Exception):
    def __init__(self, sqlstate: str, constraint_name: str | None) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate
        self.constraint_name = constraint_name


class UnknownCommitOutcome(RuntimeError):
    pass


def _deepest_postgres_error(exc: BaseException) -> BaseException:
    deepest, max_depth = exc, -1
    stack, seen = [(exc, 0)], set()
    while stack:
        current, depth = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if getattr(current, "sqlstate", None) and depth >= max_depth:
            deepest, max_depth = current, depth
        stack.extend(
            (linked, depth + 1)
            for linked in (current.__cause__, current.__context__)
            if linked is not None
        )
    return deepest


def classify_postgres_error(exc: BaseException, runs_constraint: str | None) -> RetryClass:
    deepest = _deepest_postgres_error(exc)
    sqlstate = getattr(deepest, "sqlstate", None)
    constraint = getattr(deepest, "constraint_name", None)
    races = {"x4_logical_key_uq", "x4_principal_guard_uq", "x4_claim_grant_uq"}
    result = RetryClass.DEFECT
    if sqlstate == "40001":
        result = RetryClass.SERIALIZATION
    elif sqlstate == "40P01":
        result = RetryClass.DEADLOCK
    elif sqlstate == "23505" and constraint in races:
        result = RetryClass.NAMED_RACE
    elif sqlstate == "23505" and runs_constraint is not None and constraint == runs_constraint:
        result = RetryClass.RUNS_RACE
    return result


def acceptance_receipt(
    run_id: str,
    row: Any,
    bindings: Any,
    holds: Any,
    epoch: int,
) -> AcceptanceReceipt:
    return AcceptanceReceipt(
        run_id,
        0,
        row["t0"],
        row["t_read"],
        row["t_cleanup"],
        row["horizon_version"],
        tuple(
            BindingReceipt(
                binding["router_binding"],
                PreparedKind(binding["kind"]),
                str(binding["generation_id"]),
                binding["digest"],
                binding["size_bytes"],
            )
            for binding in bindings
        ),
        tuple(HoldReceipt(str(hold["generation_id"]), hold["hold_until"]) for hold in holds),
        epoch,
    )


def full_restore_receipt(restore: Any, recovery: RestoreReceipt) -> RestoreReceipt:
    return RestoreReceipt(
        "full-database-pg-restore+journal-replay",
        restore.duration_ms + recovery.duration_ms,
        recovery.current_epoch,
        recovery.epoch_high_water,
        None,
    )

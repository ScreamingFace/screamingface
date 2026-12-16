"""FEATURE: generalized C14 qualification profiles, A3 test-only constants, and re-keyed SQL.

STORY: reconciles the 120 s fixture start window (C4) and programmatically derives the EXACT
topic-claim age from Engine Settings + TopicClaimsBucketConfig (C5-A) while holding canonical
sha256:<hex> helpers and re-keyed SQL templates for `c14_g4_candidate_v2`. Zero DB or broker I/O.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from screamingface_engine.adapters.jetstream import EventsStreamConfig
from screamingface_engine.adapters.topic_claims_jetstream import TopicClaimsBucketConfig
from screamingface_engine.config import Settings
from screamingface_engine.runner_queue import DEFAULT_ACK_WAIT_S

SCHEMA_NAME = "c14_g4_candidate_v2"
GET_SLOT_INDEX = 0

FIXTURE_START_WINDOW_S = 120
CLAIM_AGE_MARGIN_S = 3_600.0
SCALED_CLAIM_AGE_S = 120.0

AdmissionKind = Literal["run", "get"]
Row = Mapping[str, Any]


def derived_exact_claim_age_s(
    *, events_max_age_s: float | None = None, longest_run_s: float | None = None
) -> float:
    """Derive EXACT topic-claim age from production defaults via TopicClaimsBucketConfig."""
    s = Settings()
    e = s.events_max_age_s if events_max_age_s is None else float(events_max_age_s)
    r = s.run_detached_deadline_max_s if longest_run_s is None else float(longest_run_s)
    return TopicClaimsBucketConfig.for_events(
        EventsStreamConfig(max_age_s=e), longest_run_s=r
    ).max_age_s


@dataclass(frozen=True, slots=True)
class CandidateProfile:
    """Qualification timing profile (test-only; never selects production defaults)."""

    name: Literal["exact", "scaled"]
    start_window_s: int
    claims_max_age_s: float
    duplicate_window_s: float
    ack_wait_s: float
    topic_claim_budget_s: float


def build_profiles(
    *, events_max_age_s: float | None = None, longest_run_s: float | None = None
) -> dict[str, CandidateProfile]:
    exact = derived_exact_claim_age_s(
        events_max_age_s=events_max_age_s, longest_run_s=longest_run_s
    )
    return {
        "exact": CandidateProfile(
            "exact", FIXTURE_START_WINDOW_S, exact, 120.0, DEFAULT_ACK_WAIT_S, 5.0
        ),
        "scaled": CandidateProfile(
            "scaled", FIXTURE_START_WINDOW_S, SCALED_CLAIM_AGE_S, 10.0, 6.0, 3.0
        ),
    }


def validate_profile_claim_age(
    profile: CandidateProfile,
    *,
    events_max_age_s: float | None = None,
    longest_run_s: float | None = None,
) -> None:
    """Reject stale EXACT claim ages below production derivation; keep SCALED explicit."""
    exp = derived_exact_claim_age_s(events_max_age_s=events_max_age_s, longest_run_s=longest_run_s)
    if profile.name == "exact" and profile.claims_max_age_s < exp:
        raise ValueError(f"EXACT claims_max_age_s={profile.claims_max_age_s} below derived {exp}")


@dataclass(frozen=True, slots=True)
class ProposedTestOnlyPolicy:
    """Proposed A3 test-only qualification constants (NOT production limits)."""

    authority_clock: Literal["pg_clock_timestamp"] = "pg_clock_timestamp"
    horizon_version: int = 1
    t_read_window_s: int = 3_600
    t_cleanup_margin_s: int = 300
    marker_keep_grace_s: int = 60
    marker_budget_per_principal: int = 64
    marker_budget_global: int = 1_024
    duplicate_lifetime_s: int = 3_600
    quota_cap_objects: int = 256
    quota_cap_bytes: int = 16 * 1024 * 1024


def validate_slot(admission_kind: AdmissionKind, slot_index: int) -> None:
    """INVARIANT: GET uses single internal slot 0; Run preserves Candidate indices."""
    if slot_index < 0:
        raise ValueError("slot_index must be nonnegative")
    if admission_kind == "get" and slot_index != GET_SLOT_INDEX:
        raise ValueError(f"GET admission requires slot_index={GET_SLOT_INDEX}, got {slot_index}")


def canonical_sha256(payload: bytes) -> str:
    """Canonical prepared-input digest matching contracts.md:920 and schema CHECK."""
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def verified_payload(row: Row | None) -> bytes | None:
    """Verify byte length and canonical sha256:<hex> digest before release."""
    if row is None or row.get("payload") is None:
        return None
    payload = bytes(row["payload"])
    if len(payload) != row["size_bytes"] or canonical_sha256(payload) != row["digest"]:
        return None
    return payload


_S = SCHEMA_NAME
_W = "WHERE admission_id=$1 AND slot_index=$2"
_LH = (
    "a.admission_id,a.intent_fingerprint,a.t_read,a.t_cleanup,"
    "a.terminal_kind AS admission_terminal_kind,a.terminal_at AS admission_terminal_at,"
    "f.*,s.open AS authority_open,s.incarnation AS authority_incarnation,"
    f"s.key_id AS authority_key_id FROM {_S}.admission_decisions a "
)
_LT = (
    f"JOIN {_S}.admission_slots sl ON sl.admission_id=a.admission_id AND sl.slot_index=$2 "
    f"JOIN {_S}.claim_fences f ON f.admission_id=a.admission_id AND f.slot_index=$2 "
    f"CROSS JOIN {_S}.authority_state s "
)
LOCK_AUTHORITY_RUN_SQL = (
    f"SELECT 'run' AS admission_kind,r.canceled,r.stopped_by,c.state AS candidate_state,{_LH}"
    "JOIN public.runs r ON r.id=a.run_id "
    f"JOIN public.run_candidates c ON c.run_id=r.id AND c.index=$2 {_LT}"
    "WHERE a.admission_id=$1 AND a.admission_kind='run' FOR UPDATE OF r,c,a,sl,f"
)
LOCK_AUTHORITY_GET_SQL = (
    "SELECT 'get' AS admission_kind,FALSE AS canceled,NULL::text AS stopped_by,"
    f"NULL::text AS candidate_state,{_LH}{_LT}"
    "WHERE a.admission_id=$1 AND a.admission_kind='get' AND $2=0 FOR UPDATE OF a,sl,f"
)
BINDING_AUTHORITY_SQL = (
    "SELECT b.generation_id,g.digest,g.size_bytes,g.payload,g.revoked_at "
    f"FROM {_S}.input_bindings b JOIN {_S}.generations g ON g.id=b.generation_id "
    "WHERE b.admission_id=$1 AND b.slot_index=$2 AND b.router_binding=$3 AND b.input_kind=$4"
)
FENCE_SQL: dict[str, str] = {
    "grant": f"SELECT * FROM {_S}.claim_grants {_W} AND claim_id=$3",
    "confirm": f"UPDATE {_S}.claim_grants SET state=$4,confirmed_at=$5 {_W} AND claim_id=$3",
    "term": f"UPDATE {_S}.claim_fences SET terminal_reason=$3,terminal_at=$4 {_W}",
    "opseq": f"UPDATE {_S}.claim_fences SET op_seq=$3 {_W}",
    "fupd": (
        f"UPDATE {_S}.claim_fences SET current_epoch=$3,epoch_high_water=$3,"
        f"current_claim_id=$4,current_worker=$5 {_W}"
    ),
    "ev": (
        f"INSERT INTO {_S}.authority_events(event_id,admission_id,slot_index,kind,payload,"
        "journaled_at) VALUES($1,$2,$3,'begin_mint',$4::jsonb,$5)"
    ),
    "dec": (
        f"INSERT INTO {_S}.authority_decisions(admission_id,slot_index,op_seq,operation,claim_id,"
        "epoch,decision,authority_at,incarnation,key_id) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)"
    ),
    "mint": (
        f"INSERT INTO {_S}.claim_grants(admission_id,slot_index,claim_id,worker,"
        "capability_fingerprint,granted_epoch,incarnation,key_id,cutoff,state,"
        "authority_event_id,created_at) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,'minted',$10,$11)"
    ),
    "rows": (
        f"SELECT op_seq,operation,decision,epoch,claim_id,authority_at,incarnation,key_id "
        f"FROM {_S}.authority_decisions {_W} ORDER BY op_seq ASC"
    ),
    "rev": (
        f"SELECT EXISTS(SELECT 1 FROM {_S}.input_bindings b JOIN {_S}.generations g "
        "ON g.id=b.generation_id WHERE b.admission_id=$1 AND b.slot_index=$2 "
        "AND g.revoked_at IS NOT NULL)"
    ),
    "revoke": (
        f"UPDATE {_S}.generations g SET revoked_at=$5 FROM {_S}.input_bindings b "
        "WHERE b.generation_id=g.id AND b.admission_id=$1 AND b.slot_index=$2 "
        "AND b.router_binding=$3 AND b.input_kind=$4"
    ),
    "slot": (
        f"INSERT INTO {_S}.admission_slots(admission_id,admission_kind,slot_index) VALUES($1,$2,$3)"
    ),
}

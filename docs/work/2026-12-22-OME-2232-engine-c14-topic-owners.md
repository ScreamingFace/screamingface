---
ticket: OME-2232
stack: screamingface-engine
status: in_progress
started: 2026-12-22
finished:
---

# engine-c14-topic-owners -- one execution kind per root topic

## Intent

A root `GET /?q=` topic can start an ordinary run or a prepared Router run, never both. Today the
two kinds check different state: an ordinary start reads the local queue tail by topic, and a
prepared start admits in the Runs database by topic. Two Apps can both see an empty tail, so a
prepared GET after an ordinary one (or the reverse) can mix the kinds on one topic: a body from
the other run, a `202` without a job of its own, or a cancellation after enqueue. This unit adds
one durable owner row per claimed topic in the Runs PostgreSQL database (additive migration 0007,
`public.c14_topic_owners`). The first committed claim fixes the topic's kind. A start of the
other kind is refused with the existing code-less `409` before any of its effects. An ordinary
start whose owner cannot be read while the fleet switch is on fails closed with the existing `503`
before any of its effects. Ordinary-to-ordinary reuse, prepared-to-prepared duplicates and every
token, WebSocket, url4 and Run ID semantic stay as they are. Migrations 0005 and 0006 are frozen.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/runs/migrations/0007_topic_owners.py`:
  PostgreSQL-only, one transaction, 3 s lock budget; SQLite records it and creates nothing. A
  rerun after a lost migration record accepts only an ordinary permanent (logged) table with
  exactly the columns, constraints and indexes it creates; an unlogged table of the same shape is
  refused, since a crash empties it and a standby never receives its rows.
- `apps/screamingface-engine/src/screamingface_engine/runs/topic_owners.py`: the owner claim
  (insert if absent, then a separate `SELECT ... FOR UPDATE`, explicit READ COMMITTED) and the
  ordinary start's short claim transaction (3 s lock bound; the prepared claim waits within the
  prepared admission's own deadline, `TRANSACTION_S = 30.0`).
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_admission.py`: the prepared
  admission claims the `prepared` kind after its topic decision and before its clock, authority,
  inputs and capacity; an `ordinary` owner refuses it as a duplicate and rolls back everything.
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_wiring.py`: the ordinary
  claim is published to the App while the fleet switch is on (hosted PostgreSQL only); a hosted
  App with the switch on and no PostgreSQL Runs database refuses to start (`check_fleet_store`,
  called from `runs/wiring.py` at install when Runs are off and after the store opens otherwise).
- `apps/screamingface-engine/src/screamingface_engine/rest/topic_owner.py` and one call in
  `rest/routes.py`: the ordinary root GET claims its topic after every existing check and before
  the topic claim, the queue read, the audience hold and scheduling.
- `apps/screamingface-engine/src/screamingface_engine/config.py`: the fleet switch comment names
  the ordinary owner claim.
- `docs/spec/2026-11-16-router-recipe-extension/contracts.md`: the narrow cross-kind `409`, the
  shared-mode `503` and the sticky ordinary owner, in the C14 response table and prose.
- Tests and publication metadata: 6 new unit and PostgreSQL test modules; one owner-approved
  protected line in `tests/unit/test_run_migration_marker_callers.py` recorded in
  `.claude/test-change-approvals/OME-2232.json`; task mirror
  `docs/tasks/2026-12-22-OME-2232-engine-c14-topic-owners.md`; and this ledger.
  `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains dormant `[]`.

## Test plan

- Migration: SQLite no-op; PostgreSQL fresh and upgrade from 0006 add exactly one table, index and
  constraints, frozen C14 catalog unchanged; the previous Engine plans nothing on the expanded
  database and keeps serving; a held lock fails it whole within 3 s; a lost migration record
  after a committed table is reconciled only for an exact match, and an unlogged table of the
  same shape is refused with nothing recorded and its rows kept.
- Start: a hosted App with the switch on and Runs off, or with no PostgreSQL store, refuses to
  start, advertised or not, and registers and starts nothing; a local App and a switch-off App
  start as before, with no claim.
- Claim: ordinary then prepared and prepared then ordinary on one topic, in both orders and
  concurrently on two connections; same-kind controls; a concurrently removed owner aborts with
  nothing written; an expired token cannot make a new ordinary reservation.
- Prepared admission: decision first (duplicate and stop marker keep their answers even with an
  ordinary owner); an ordinary owner rolls back the decision, holds and charge.
- Root GET: an ordinary start on a prepared topic is the code-less `409` with no queue read, hold
  or schedule; an unreadable owner is the `503` with nothing scheduled; the switch off keeps the
  legacy path with no lookup.
- Dual-Python gates (`3.12.9` and `3.13.11`), layering, PostgreSQL and NATS lanes, and a two-App
  PostgreSQL 16 plus NATS JetStream run of the cross-kind cases.

## Acceptance

- No root topic ever carries both kinds; every existing answer of a single-kind topic is
  unchanged; dual-Python gates and the PostgreSQL lanes are green;
  `URL4_CLOUD_ADVERTISED_CAPABILITIES` stays `[]` and the fleet switch stays off by default.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 16 Engine and contract files (new: `runs/migrations/0007_topic_owners.py`,
  `runs/topic_owners.py`, `rest/topic_owner.py`; changed: `config.py`, `rest/routes.py`,
  `runs/prepared_admission.py`, `runs/prepared_wiring.py`, `runs/wiring.py`,
  `docs/spec/2026-11-16-router-recipe-extension/contracts.md`; new tests:
  `test_run_migration_topic_owners.py`, `test_run_migration_topic_owners_recovery_pg.py`,
  `test_topic_owner_claim.py`, `test_topic_owner_claim_pg.py`, `test_topic_owner_fleet_store.py`,
  `test_topic_owner_root_get_pg.py`; one owner-approved line in
  `tests/unit/test_run_migration_marker_callers.py`), plus
  `.claude/test-change-approvals/OME-2232.json`,
  `docs/tasks/2026-12-22-OME-2232-engine-c14-topic-owners.md`, and this ledger (19 files total).
- **Commits:** On branch `OME-2232-engine-c14-topic-owners`.
- **Gates:** Verified locally on Python `3.12.9` and `3.13.11` (`ruff check`, `ruff format --check`,
  `pyright`, `uv lock --check`, layering, full suite with coverage, PostgreSQL lane `-m needs_postgres`,
  mirror and approval checks). The local macOS NATS JetStream lane passes except three worker-spawn
  tests that hit `setrlimit(RLIMIT_AS)` on macOS identically on the base commit (`853753f41`).
  Migrations `0001`-`0006` and both C14 SQL files are byte-identical to base.
- **Deviations:** The migration tests are split into two modules to keep each file under 450
  lines. The protected assertion in `test_run_migration_marker_callers.py:114` now checks that
  `0006` immediately follows `0005` under `.claude/test-change-approvals/OME-2232.json`.
  `runs/wiring.py` was already over 450 lines at the base commit (454 -> 458 lines) and gains only
  the import and two calls to `check_fleet_store` defined in `runs/prepared_wiring.py`.

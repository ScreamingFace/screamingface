---
ticket: OME-2079
stack: screamingface-engine
status: done
started: 2026-11-30
finished: 2026-11-30
---

# c14-x4-bk4-qualification - qualify PostgreSQL authority locally

## Intent

Implement the approved local, non-production C14 X4 authority-B/PostgreSQL-K4 qualification harness.
Exercise immutable prepared generations, atomic accepted maps and holds, sharded physical quotas,
durable ClaimFence epochs/terminal state and restore high-water without adding or modifying any shipped
model, migration, repository, dependency, runtime, marker, CI or deployment path.

## Planned changes

- Add only the reviewed `tests/qualification/c14_x4/x4_*`, `conftest.py` and `test_x4_*` paths.
- Use a digest-pinned PostgreSQL 16.16 disposable database, real Runs migrations and a separate
  qualification-only `c14_x4` schema with named constraints.
- Implement framework-free protocol values, exact SERIALIZABLE transaction/error classification,
  quota/hold/sweep lifecycle, durable ClaimFence journal/restore and measurement receipts.
- Add deterministic positive schedules and planted READ COMMITTED, missing-lock, leaky-pool,
  fresh-epoch, broad-23505 and no-lock-op-seq controls.
- Record the qualification results in this ledger and mirror OME-2079 in
  `docs/tasks/2026-11-30-OME-2079-c14-x4-bk4-qualification.md`.

## Test plan

- Preserve the implementation/correction RED receipts, then rerun the final candidate on current main.
- Default invocation collects and skips PostgreSQL cases without Docker; explicit local qualification
  runs the digest-pinned database schedules on Python 3.12 and 3.13.
- Run worker no-database/layering tests, Ruff, format, Pyright, Engine gates and repo gates.
- Record pool 5/20, 100 stalled-consumer, WAL/relation/vacuum/Run-latency and complete logical
  pg_dump/dropdb/createdb/pg_restore receipts without inventing production thresholds.
- Verify exact qualification-only manifest, file budgets, PostgreSQL digest and candidate seal.

## Acceptance

- Accepted state always has one exact immutable generation map, hold, epoch-zero fence and fixed
  t0/read/cleanup window in the same SERIALIZABLE transaction.
- Claim begin/retry/takeover/release/terminal has durable claim-grant identity, monotonic journaled
  epoch/op_seq, exact five-class refusal behavior and no stale or post-terminal byte release.
- Quota shards cannot overshoot, later hot-generation holds avoid quota rows, and sweep/revoke cannot
  delete held or replacement generations.
- Restore starts closed, rotates signing authority, replays high-water/tombstones and classifies every
  pre-restore object as superseded or terminal unless authentication identity is unavailable.
- All planted controls fail their oracle; the real harness passes without production imports or
  connection leaks.
- Production activation requires separate qualification.

## Outcome

- The change adds 17 Python files under `tests/qualification/c14_x4/`, this ledger and the
  task mirror. All 17 qualification files match the reviewed replay on the publication base.
- After a real `40001`, a retry into closed authority returns `unavailable` without journaling
  the aborted decision. A takeover before confirmation returns `superseded`; the winner can read.
  Both begin paths recheck authority after the transaction and journal write. If authority is
  still closed at that read, begin returns `unavailable`; release returns no bytes. A confirmation
  committed before closure remains durable and journaled.
- Complete logical restore covers a lost claim acknowledgement, takeover, a durable unconfirmed
  grant, terminal replay, retired signing identity and a second restore before the next mint.
- Separate PostgreSQL connections witness the wait on the global quota row and the staged logical
  key. When blocked there, the operation must leave the later row lockable with `NOWAIT`.
  Reversing quota order or dropping the expiry prelock causes a real PostgreSQL lock error.
- The default qualification suite passed 12 tests and skipped 79 without Docker. Digest-pinned
  PostgreSQL 16.16 qualification plus the worker no-database tests passed 93 tests on each of
  Python 3.12.9 and 3.13.11. The suite detected all 13 named mutations. The full Engine gate passed
  on both interpreters, and all eight repository checks passed.

## Remaining qualification limits

- A close, rotation and reopen before the final read can let begin return an old grant because the
  final read checks only whether authority is open. Release rejects the old grant as `superseded`.
- Removing the in-transaction open check from release was detected by a separate concurrency
  probe, but not by the qualification suite. The check remains necessary when closure occurs
  between release's initial open check and its transaction.
- If journal recovery fails while a release is waiting, release can commit an `unavailable`
  decision but fail to append it to the damaged journal and raise `JSONDecodeError`. It returns
  no bytes in that schedule.
- Restore uses `pg_dump`, `dropdb`, `createdb`, `pg_restore` and external journal replay. It does
  not exercise physical WAL recovery or HA promotion. The acknowledgement-loss control uses a
  post-commit hook. These tests do not establish production readiness.

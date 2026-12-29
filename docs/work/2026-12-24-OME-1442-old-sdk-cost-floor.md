---
ticket: OME-1442
stack: scoreboard
status: done
started: 2026-12-24
finished: 2026-12-27
---

# OME-1442 — quarantine incomplete old-SDK cost claims

## Intent

SDK versions before 0.1.2 could label cached spend complete without counting cache savings. Keep these submissions ranked by score but remove their untrustworthy cost from public cost comparisons. Preserve the submitted amounts privately for an operator to restore after verification.

## Planned changes

- Add a cost-policy helper and use it in initial storage and authorized replay enrichment.
- Add three nullable claim columns and a forward migration; do not backfill.
- Add a dry-run-first restore CLI for explicitly named score IDs.
- Add focused version, route, replay, export, restore and migration tests, plus operator documentation.
- Declare packaging as a runtime dependency for PEP 440 version comparison.

## Test plan

- RED: old screamingface client complete cost becomes partial and unpublished.
- Version floor, prerelease/postrelease, invalid/empty version, other/no client, zero and savings.
- Replay ownership, fill-only published amounts, atomic cost snapshot, clearing claims after trusted replay.
- Restore dry run, refusal and rollback; private claims absent from exports and public reads.
- Migration existing-row preservation; SQLite and PostgreSQL; full scoreboard gates.

## Acceptance

- Only complete costs from screamingface versions below 0.1.2 (including invalid versions) are demoted.
- Claims cannot enter public DTOs or Pareto input; existing export bytes and rows remain unchanged.
- A same-owner complete resubmission from an unaffected client may fill the demoted cost and clear its claim. A published cost is never overwritten.
- Operator restore validates the entire named selection before an atomic confirmed write.

## Outcome

- **Actual files:** Planned policy, store, model, migration, CLI, runtime dependency and operator docs; six new test files; approved private-column allowlist update and manifest; spec, plan and task mirror.
- **Commits:** Implementation commit: `fix(scoreboard): quarantine old SDK cost claims`.
- **Gates:** Full scoreboard and repository gates green; PostgreSQL affected-path suite 125 passed, including row locking and the real migration chain.
- **Deviations:** Existing read-DTO coverage test needed a private-field allowlist update, approved by the user on 2026-12-27 and pinned in OME-1442.json. CodeGraph found regrades needed to carry source claims with their existing source costs; fixed with two regression cases.

## Verification log

- RED: old client `0.1.1` returned complete instead of partial on current main.
- Focused SQLite checks: 32 passed, covering policy, HTTP, replay, export bytes, operator CLI and migration.
- Restore command initially failed collection before implementation, then passed dry-run/refusal tests.
- CodeGraph traced initial inserts, replays, regrades and ScoreSchema callers. Found and reproduced
  two regrade claim mismatches, then copied the source claim with its existing cost snapshot.
- PostgreSQL focused suite after the correction: 41 passed, including the deployed migration
  chain and an observed row-lock wait followed by refusal after a competing cost correction.

## Final self-review

- CodeGraph traced initial inserts, authorized replay, regrades, restore and ScoreSchema callers.
- Private claims never enter DTOs/export bytes; no public contract or existing-row backfill.
- Snapshot updates remain within existing owner checks and row locks. Operator restoration is
  explicit, validates the whole selection and does not overwrite published costs.
- No remaining verified in-scope findings. No UI change or production data write.
- Linear remains In Progress while the draft PR awaits review and merge.

## Review corrections — 2026-12-29

- Reproduced 11 failing cases in a new regression file before changing the implementation.
- Regrades now carry the source enrichment date into frontier history and retain the original
  submission date for ties. Confirmed restoration requires the full `--yes` flag.
- The locked restore query reads retained amounts as text so validation can refuse malformed
  or sub-microdollar values before SQLite decimal rounding. Added the PostgreSQL lock test to CI.
- Complete screamingface costs use the full SDK version for comparison. Unparseable versions
  demote the cost, and only versions that cannot fit or round-trip through storage are omitted.
- Focused SQLite run passed 45 tests with the PostgreSQL lock test skipped. The PostgreSQL run
  passed 43 tests including the lock test, with three SQLite-only cases skipped. Scoreboard
  Ruff checks, formatting and Pyright passed.

## Second review correction — 2026-12-29

- Reproduced a SQLite regrade turning a rejected `0.0000001` claim into a restorable zero.
  Regrades of claimed scores now read the original amounts with the same validation as the
  restore command. A corrupt claim leaves the regrade partial with no retained amounts.
- Focused tests including regrade routes passed 73 on SQLite and 70 on PostgreSQL. Only
  backend-specific cases skipped. The PostgreSQL lock test, Ruff and Pyright passed.

## Third review correction — 2026-12-29

- Reproduced a private purge accepting an outdated export and deleting a restored cost on
  PostgreSQL. Confirmed restores now lock the benchmark before scores. The waiting purge
  rejects the stale export and preserves the restored spend and savings. Dry runs are unchanged.
- Focused tests passed 56 on PostgreSQL and 58 on SQLite, with only backend-specific skips.
  Ruff and Pyright passed for both changed Python files.

## Fourth review correction — 2026-12-29

- Confirmed restores lock the benchmark row by ID without reading visibility. Public and
  private restores still work, and the visibility guard passes unchanged.
- Reproduced three stale regrades on PostgreSQL. Regrades now read spend, savings, raw claims
  and enrichment time together after locking the benchmark. Tests cover a correction, a
  restoration, a newly retained claim and a deleted source.
- Focused tests including regrade routes passed 91 on PostgreSQL and 89 on SQLite. Only
  backend-specific cases skipped. Ruff and Pyright passed for the changed Python files.

## Preview lock order — 2026-12-29

- Restore previews now lock the benchmark before scores to prevent deadlocks with deletion
  previews. The PostgreSQL regression failed before the fix and now verifies the lock order
  and unchanged score. Focused PostgreSQL tests passed 112 with four SQLite-only skips.
  Ruff and Pyright passed for both changed Python files.

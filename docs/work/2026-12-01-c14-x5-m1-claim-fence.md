---
ticket: OME-2080
stack: screamingface-engine
status: done
started: 2026-12-01
finished: 2026-12-01
---

# c14-x5-m1-claim-fence — local in-memory claim-epoch qualification

## Intent

Qualify the frozen C14 ClaimFence contract in memory before any worker, broker, PostgreSQL, or
production integration relies on it. The unit proves that replacement claims fence stale confirmation
and retry paths, every refusal releases zero prepared bytes, and a live claim can read only the named
Router binding accepted for its Candidate.

## Planned changes

Exactly seven new technical files under
`apps/screamingface-engine/tests/qualification/c14_x5/`, plus this ledger:

- `x5_ledger.py` (maximum 120 lines): monotonic per-Candidate operation rows.
- `x5_oracles.py` (maximum 240 lines): release, confirmation, sequence, and refusal oracles.
- `x5_fence.py` (maximum 360 lines): frozen values and signatures, authenticated in-memory fence,
  two-step begin with a journal hook, release, terminal, and sweep.
- `x5_fence_controls.py` (maximum 240 lines): four named planted defects.
- `test_x5_oracles.py` (maximum 300 lines): direct oracle violations and boundaries.
- `test_x5_fence_contract.py` (maximum 420 lines): contract cases 1-8 and 10-12.
- `test_x5_profiles.py` (maximum 150 lines): layout, profile, and signature pins.

Combined M1 technical cap: 1,830 lines. No `__init__.py`, `conftest.py`, basename overlap, prior M0/X4
edit, production source, dependency, lockfile, CI, broker, database, or task-mirror change.

## Test plan

- **RED 1, shared signature:** import the absent M1 fence and pin the normalized signatures of
  `begin`, `release(grant, router_binding, kind)`, `terminal`, and `sweep`, plus refusal priority.
- **RED 2, decisive schedule:** lose claim 1's acknowledgement, let claim 2 replace it during claim
  1's journal/confirm window, then prove stale confirmation and retry return `superseded`, mint
  nothing, release zero bytes, and leave claim 2 able to read only its requested binding.
- Cover same-claim retry, changed worker/fingerprint, integrity failure above current, authentication,
  expiry, revocation, terminal precedence, two same-kind bindings, release/terminal races, and
  monotonic unique `op_seq` rows.
- Prove `RetryMintsFence`, `NoConfirmRecheckFence`, `NoLockSeqFence`, and `AnyBindingFence` are each
  killed by a named contract or oracle test.
- Run focused tests on Python 3.12 and 3.13, then Ruff, format, Pyright, full Engine gates on both
  interpreters, repository gates, line caps, immutable-scope checks, and publication scan.

## Acceptance

- Shared signatures and refusal order exactly match the frozen contract:
  `terminal > superseded > expired > revoked > unavailable`.
- No live grant leaves the first begin step; confirmation rechecks epoch, terminal, cutoff,
  revocation, incarnation, and key id.
- The lost-ack/replacement schedule passes with zero stale bytes and no stale mint.
- Release returns only the named accepted Router binding and kind.
- `op_seq` is unique and increasing in lock order; all observable decisions have ledger rows.
- Contract cases 1-8 and 10-12 pass; PITR case 9 remains X4-only.
- All four planted controls are detected by the suite.
- Seven technical files stay within individual caps and the 1,830 combined cap.
- Python 3.12/3.13 focused checks and all Engine/repository gates pass on one exact candidate.
- Production, worker/broker, PostgreSQL, capability activation, M2/M3, D5, and post-release overlap
  remain out of scope and on HOLD.

## Independent review correction

- **F1/R1 retained (P1):** release must authenticate the current authority and match the exact
  recorded grant. Unknown claim ids, altered grant fields, cross-key/incarnation issuers,
  unconfirmed grants, and epochs above current return unavailable with zero bytes. A recorded lower
  epoch remains superseded under the frozen priority.
- **F2/R2 retained (P1):** pin concrete implementation signatures and all five layout rules, not
  only the abstract protocol and seven M1 basenames.
- **F3 retained (P2):** strengthen the authority-order oracle to track prior mint high-water and
  reject any grant or mint after terminal. Record authority time, incarnation, and key id; keep
  decision vocabulary inside the frozen set.
- **F4 retained (P2):** execute both terminal/release lock orders deterministically.
- **F5 retained (P3):** replace the constant-sequence control with a gated read/increment outside
  the Candidate lock and prove concurrent operations collide.
- **R3 and advisories retained:** add independent confirm-window terminal, exact-cutoff, revocation,
  and identity rotations; prove lost-ack unconfirmed release and mint high-water; pin begin priority
  pairs. Update the Outcome with any residual limitation instead of claiming none.

## Final test-only review correction

- **Recorded above-current release pin:** case 12 now releases the exact recorded grant after its
  stored epoch is injected above current and requires zero-byte unavailable. Removing only the
  recorded above-current source guard turns this case red on both Python lanes; normal source is
  green. This is separate from the existing unrecorded forged-grant cases.
- **Release-order advisory:** integrity-first versus frozen state-priority after authority rotation is
  a contract decision for M3. M1 source remains fail-closed and unchanged; no ordering claim beyond
  the currently pinned classes is added here. M3 stays gated on an explicit decision.
- **Sequence-control fidelity:** `record_unchecked` now advances its counter after append. Sequential
  outside-lock records are unique; two gated concurrent reads still collide and the oracle rejects
  them. The control now depends on the race it models.
- **Additional non-blocking pins:** confirmation rotates incarnation and key independently. Release
  refuses forged grants with either field changed. An unrecorded lower-epoch grant stays unavailable;
  invalid signatures append no row; oracle tests reject naive authority time, empty key id and
  decisions outside the frozen vocabulary.
- **Remaining nits:** refusal-order combinations beyond the approved case-5 pairs and additional O4
  minter assertions are not M1 blockers. They remain later qualification hardening, not established
  guarantees. No M2/M3 behavior is inferred from them.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** exactly the seven planned technical files plus this ledger. M0, X4, task mirror,
  production source, dependency, lockfile, CI, broker, database, and capability paths are unchanged.
- **Initial RED/GREEN:** signature collection first failed because `x5_fence` was absent. Further REDs
  required the two-step authority model, pure oracles, four planted controls, fixture-only state
  mutation, and child disposition.
- **Review RED/GREEN:** independent probes showed release returned bytes for cross-authority and
  altered grants and classified unknown/future grants as superseded. New REDs also required exact
  implementation signatures, complete layout guards, terminal/cutoff/revocation/identity confirmation
  rechecks, mint high-water, both terminal/release lock orders, and a gated sequence race. All are
  green. The final test-only correction adds the recorded above-current release half of case 12;
  removing only that guard is red on both Python lanes. The focused directory is now 50 passed and
  32 unchanged M0 skips on each lane.
- **Finding disposition:** F1/R1 release now requires the exact recorded grant, current issuer and
  active state; unknown, altered, unconfirmed, cross-key/incarnation and above-current grants are
  unavailable with zero bytes, while exact lower recorded epochs remain superseded. F2/R2 concrete
  signatures and all five layout rules are pinned. F3/O1 tracks prior mint high-water and forbids
  grants/mints after terminal. F4 executes both lock orders. F5 uses a two-party gate between
  out-of-lock sequence read and append. R3 mutates terminal, exact cutoff, revocation and identity in
  the journal window. All required M1 review findings are closed on these bytes. Release ordering
  after authority rotation remains an explicit pre-M3 contract decision, not an M1 source defect.
- **Ledger evidence:** rows now carry authority time, incarnation and key id; decision values stay in
  the frozen vocabulary; a refused new claim is `begin_mint`, and an active retry records granted
  classification before the independent confirmation row.
- **Controls:** named tests kill stale retry re-mint, skipped confirmation recheck, a concurrent gated
  duplicate `op_seq`, and binding-insensitive release. Sequential outside-lock records remain unique,
  proving the sequence defect depends on the race. Separate lock-removal and recorded-above-current
  guard mutants are killed and restored.
- **Size:** technical files total 1,519 lines against the 1,830 cap. Individual counts are fence 360,
  ledger 113, oracles 128, controls 202, contract tests 417, oracle tests 197, and profile tests 102;
  every file is within its approved cap.
- **Commits:** none; staging and commit are outside this work item.
- **Gates:** Ruff, format, Pyright, layering, coverage, and the full Engine stack are all green on
  Python 3.12.9 and 3.13.11 on current main `564279b77`. Repository gates are 8/8 green on this
  completed ledger.
- **Deviations and limits:** no approved-scope deviation remains. This is a local synthetic memory
  model: it does not qualify broker schedules, PostgreSQL integration, worker disposition in a real
  child, physical recovery, post-release provider overlap, or activation. The release-order question,
  additional refusal-order combinations, and extra O4 minter assertions are not established here.
  M2, M3, D5, broker/live work, post-release overlap, and production remain HOLD.

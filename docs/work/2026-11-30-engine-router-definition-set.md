---
ticket: OME-2086
stack: screamingface-engine
status: done
started: 2026-11-30
finished: 2026-12-01
---

# engine-router-definition-set — atomic Unit 6 Router provenance

## Intent

Compose one local Engine candidate that freezes exact static Router declarations before effects,
compares replay provenance before evaluation, writes classification capture outcomes and seals the
exact manifest, and authorizes scoring capture only for an exact live declaration in capture mode.
The candidate is atomic: no declaration, replay, writer, or guard leaf may land alone.

## Planned changes

- Preserve the reviewed declaration set, exact membership order and terminal revocable lease.
- Preserve one strict replay provenance GET, malformed refusal fail-closed behavior, no fallback, and
  cancellation precedence.
- Preserve capture identity (Case, binding, Attempt, occurrence), synchronous probe read, exactly one
  outcome on each allocated exit, D1 seal identity, optional two-argument seal compatibility, and one
  POST attempt. A seal from a context whose lease was revoked posts nothing, even with no expected set.
- Thread the run's scanned declaration set from `execute` through `_evaluate_in_copy` into the seal,
  so the seal compares the live lease against what the run scanned instead of re-reading the lease.
- Add only the narrow scoring-capture guard: exact live binding/revision plus capture tally/mode;
  open-copy failure still runs live without capture effects and remains partial.
- Wire replay and writer through the real executor while retaining synchronous `run_case_files`
  binding, seal inside the declaration lease, revoke/reset before awaiting `case_files.aclose()`, and
  preserve `bridge.close()` plus the primary refusal/cancellation outcome.
- Remove the duplicated declaration helper/import from the executor, retarget the three declaration
  monkeypatch sites, and add the replay safe-error raise-site inventory.
- Add the capture-guard integration suite, this consolidated ledger and the OME-2086 task mirror.

## Exact scope and caps

- Definition set <=220; Gateway endpoints exactly 394; corrective retains reviewed blob; Router ADMIT
  <=350; executor <=1457 after the approved comment-only trim.
- Declaration tests retain reviewed counts; replay module <=120 and its two tests <=400 each.
- Capture outcomes <=405; error text <=231; classification <=425; connector <=873.
- Classification writer and seal tests <=430 each; capture-guard integration test <=350.
- Final scope is 17 source/test paths, this ledger and the OME-2086 task mirror. No leaf prep ledger,
  dependency, lockfile, CI, schema, capability, SDK, Studio, C14 or Gateway edit.

## Test plan

- **Replay RED:** real executor mismatch/unavailable/cancellation stops before provider/file/C5; direct,
  Router-free, malformed and intent-only controls make zero provenance requests.
- **Writer RED:** non-None Case identity, synchronous probe read before projection, pre-occurrence
  identity refusal, exactly-one outcome on cancel/deadline/exhaustion, expected-None compatibility,
  and exact object-identity seal.
- **Guard RED:** real executor runs of a Router block on a simulated Gateway: declared Fixed and
  Choice scoring capture, and the same Router under the Router-answer entry, open, admit, classify
  with copy headers and one outcome, and seal the exact manifest; open-copy failure runs live without
  capture headers/occurrence/outcome; absent/no-tally/non-capture/replay/revoked/missing/intent-only/
  mismatched declarations refuse at ADMIT with zero requests; an undeclared optional call has no
  effect, a later exact call captures and the run fails without `Completed`; a run stopped during the
  ADMIT preflight never classifies or seals and its late children refuse with zero requests.
- **Seal RED:** the seal receives the scanned set itself; a live lease that is not that object seals
  nothing.
- **Cleanup RED:** normal, failed, terminal-latch and canceled exits revoke the declaration lease,
  complete owned upload/decode work and refuse late children. Failed non-canceled runs seal before
  revoke; cancellation skips seal. Replay refusal performs only its provenance GET and zero uploads.
- Kill and restore replay placement/helper duplication, Case identity/probe/seal compatibility,
  every capture-guard term and case-file cleanup/order mutants.
- Run focused Unit 6 plus all four merged case-file suites on Python 3.12 and 3.13, then Ruff, format,
  Pyright, layering, full Engine and URL4 suites and repository gates.

## Acceptance

- Membership remains before first-run, input, codec, preflight, files, classification occurrence,
  Gateway and C5 effects; recovered membership failure remains terminal without replacing an active
  refusal or cancellation.
- Replay is exact, one-read, strict and no-effect on every refusal; malformed non-string refusal codes
  become permanent unavailable without leaking text or falling back.
- Capture/writer outcomes, binding identity, Case identity, deadlines, cancellation and seal behavior
  match the reviewed leaves exactly.
- Scoring capture requires exact live declaration and capture tally/mode, but never requires a copy id.
- Case-file cleanup remains awaited after lease revocation with holder/client alive; primary errors and
  cancellation survive cleanup and bridge closing.
- Every file meets its cap; exact composition, focused/mutation receipts and dual project gates bind one
  unstaged/uncommitted seal for two independent reviews.
- Local checks do not establish deployment. Verify the merged Engine revision and run the Laya
  smoke separately on dev. Capability rollout, C14 and production activation remain on hold.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the 19 planned paths in the merged change: 17 Engine source/test paths,
  this ledger and the OME-2086 task mirror. Line counts: definition set 220, Gateway endpoints 394,
  corrective 417, Router ADMIT 340, executor 1,456, capture outcomes 403, error text 229,
  classification 421, connector 869, replay module 87, replay tests 312 and 254, writer tests 326
  and 143, capture-guard integration test 349. Every file is within its cap.
- **Leaf parity:** the declaration, replay and writer leaf fingerprints were recomputed from their
  sources. Byte-identical paths match their leaves; connector and capture outcomes equal a clean
  three-way merge of current main with the writer leaf (and, for capture outcomes, the replay
  leaf); the declaration test differs from its leaf only at the three line-neutral
  `gateway_endpoints` monkeypatch targets.
- **Executor:** `_drive` passes the scanned set to `_evaluate_in_copy`, which hands that object to
  the seal. `bind_declarations(None)` binds nothing, so only direct and non-text runs hold no lease; a chat run binds its scanned, possibly empty, set.
- **Tests:** the capture-guard integration file is new in this unit (its earlier helper-only
  revision never landed). Its 21 tests drive the real executor, Router ADMIT, classification and
  seal against a simulated Gateway: Fixed, Choice and Router-answer scoring capture seal the exact
  scanned manifest; an unopened copy runs live; an equal but different live set seals nothing;
  eight ADMIT rows cover exact, unleased, no-tally, normal, replay, intent-only, mismatched and
  missing declarations; an undeclared optional call is absorbed, a later exact call captures and
  the run fails; a run stopped during ADMIT never classifies, remembers or seals and its late child
  is refused (revoked lease). The cleanup test holds one real Case-file decode in flight (decode
  and uploader are test doubles) and covers normal, failed, latched and canceled exits; a replay
  miss with an attachment makes only the provenance GET.
- **Mutation:** 54 single mutants, each applied alone to a separate copy of the source and restored,
  against 75 related unit files (2,039 tests) on Python 3.13 and 3.12: all 54 killed on both, with
  identical killing tests. They include every guard term, the revert to the unconditional
  scoring+capture refusal (killed by eight integration tests), the seal re-reading the live lease,
  the scanned set not threaded, cleanup not awaited and lease revocation removed.
- **Gates:** Engine gates (append-only, Ruff, format, Pyright, layering, full suite with coverage)
  green on Python 3.13.11 and 3.12.9; URL4 gates and repository gates green.
- **Delivery:** [#2199](https://github.com/ScreamingFace/screamingface/pull/2199) squash-merged on
  2026-12-01 as `82dfb56ac`. The landed diff matches the independently approved 19-path revision.
  Engine checks on Python 3.12 and 3.13, E2E replay, CodeQL, mirror status, and image builds passed.
- **Deviations:** none in scope. Dev rollout and Laya verification follow separately; neither was
  observed by the implementation checks.

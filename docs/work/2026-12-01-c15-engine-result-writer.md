---
ticket: OME-2101
stack: screamingface-engine
status: done
started: 2026-12-01
finished: 2026-12-02
---

# c15-engine-result-writer — the dormant Engine writer of `candidate-result.v2` (C15, result writer)

## Intent

Land the Engine half of the C15 stored-result contract
(`docs/spec/2026-11-16-router-recipe-extension/contracts.md`, C15, "Engine writer"), after the
SDK reader that is already on `main`:
- **Partition.** `screamingface.candidate-result.v1` is every Router-free result, byte for byte as
  today, and never carries a Router key: a top-level `router_definitions`, or a `router` key on a
  Case or Attempt operation, `null` included. `screamingface.candidate-result.v2` carries Router
  data: a non-empty `router_definitions` or a non-null record, so a `null` key alone fits neither
  contract. The Engine `CandidateResult` refuses either mislabel, the same verdict as the SDK
  reader.
- **Writer.** The held (`finish_result`) and parked (`finish_body`) builders derive the contract
  from content the same way, run the record-revision check on the same pairs, and give identical
  bytes. A v2 body is strict (no non-finite number, strict UTF-8); a Router-bearing result with a
  non-finite number is refused at finish with a named error. A v1 body keeps `compact_json`'s
  bytes, `NaN` included.
- **Operations.** Attribution enters a Router's named block and its gated iterates, so the JOIN
  operation carries its completed C5 record and every Router model call that ran is an
  operation; an unselected candidate, gated and never called, is none.

The writer is dormant: nothing advertises `router-v1` (C12), no capability, deployment or
activation changes, and the legacy audit and reader qualification before activation (C15
rollout, third and fourth steps) stay open.

## Planned changes

Product (`apps/screamingface-engine/src/screamingface_engine/benchmarks/`):
- `contract.py`: `CANDIDATE_RESULT_SCHEMA_V2` beside the unchanged v1 constant (Benchmark
  revisions and imported fingerprints hash v1); the partition in the `CandidateResult` validator,
  through one shared reading of a Case's Router keys and record pairs.
  WHY here although the file is over 450 lines: the partition is this model's own schema rule,
  replacing its single-schema check; no new responsibility enters the file.
- `operation_outputs.py`: one named-block pattern for a Gate's or a Router's block (attribution
  enters it; a root reference follows it to its JOIN); the gated-iterate pattern adds a Router's
  `sel`, `cK`, `d` and `panel` iterates; the one-claimant projection copies the JOIN's record,
  passing `router` only when there is one.
- `result_builder.py`: each mark keeps its Case's Router keys, record pairs and whether it holds a
  non-finite number; both finishes choose the same contract, check record revisions on the same
  pairs and refuse a non-finite Router-bearing result; an optional `router_definitions` input; the
  parked head takes the marks' contract.
- `result_body.py`: the strict v2 encoder (same bytes as `compact_json` for finite values,
  `allow_nan=False`, strict UTF-8), chosen by the head's `schema`.
- `grading_endpoints.py`: the inline lane encodes a whole payload through the same choice.

New tests (`apps/screamingface-engine/tests/unit/`):
- `test_router_result_partition.py` and the shared corpus
  `data/combine_contract/candidate_result_partition.json`;
- `test_router_result_writer.py`;
- `test_router_operation_projection.py`.

Prior test, owner-approved on 2026-12-01:
`apps/screamingface-engine/tests/unit/test_router_result_reader.py`, blob
`943def59c51f6f5157ae378c229c2821222e38ea` to `db47823a0754296367aff406cfd29c65cccc3f72`: one
import (`CANDIDATE_RESULT_SCHEMA_V2`) and five Router-bearing `_candidate(...)` calls that now
name `schema=CANDIDATE_RESULT_SCHEMA_V2`. No assertion changes. WHY: construction keeps the
explicit `schema` (default v1), because deriving it from content would diverge between keyword
construction and `model_validate`, and the SDK reads a missing `schema` as v1.

No dependency, lock, SDK, url4, Studio, deployment or capability change.

## Test plan

RED first, each on Python 3.13 and 3.12:
- Partition: v1 with `router_definitions`, with a Case or Attempt operation `router`, or with
  `"router": null` is refused; v2 with no Router data (a `null` key alone included) is refused; v2
  with Router data is accepted; an unknown schema is refused. One shared v1/v2 corpus gives every
  row the verdict the SDK reader gives.
- Held and parked parity: Router-free gives v1; an operation `router` only, and
  `router_definitions` only or with records, give v2 with identical bytes in both modes; a record
  whose revision differs from its row is refused at finish; a non-finite number in a
  Router-bearing result is refused with the named error in both modes, and no v2 body holds a
  `NaN`, `Infinity` or `-Infinity` token.
- Scorer result: a non-finite `score`, `metrics` value or named score from the scorer callback of
  a Router-bearing result is refused with the named error in both modes; a Router-free result
  keeps today's validation error; a finite scorer result reaches every lane unchanged.
- v1 identity: Router-free held and parked bodies equal `compact_json` of the payload, `NaN`
  included; the v1 constant and the pinned Benchmark revisions are unchanged; a Router-free held
  finish dumps no whole payload before delivery.
- Encoders: the inline whole-text and the streamed body give the same v2 bytes; a lone surrogate
  in a v2 body fails to encode, a v1 body encodes as today.
- Operations: a Router block's JOIN carries its record, the selected candidate's model is an
  operation and the unselected one is none; a Router-free candidate keeps its operations' keys.
- All prior tests stay green and unmodified, except the approved delta above.

## Acceptance

- Every row above passes on Python 3.13 and 3.12; the approved prior-test blob is exact.
- `run_gates.py screamingface-engine` passes, including the append-only check against the
  issue-bound test-change approval record.
- Activation HOLD: nothing advertises or activates the writer; the legacy audit and reader
  qualification remain before activation.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
  - `apps/screamingface-engine/src/screamingface_engine/benchmarks/`: `contract.py` (the v2
    constant, `router_content`, `check_result_partition`, the partition in the validator),
    `operation_outputs.py`, `result_body.py` (`strict_compact_json`, `payload_json`, strict v2
    bodies), `result_builder.py`, `grading_endpoints.py`, and the new `result_contract.py`
    (`stored_schema`, `NonFiniteRouterResultError`, `refuse_nonfinite`, `holds_nonfinite`).
  - `apps/screamingface-engine/tests/unit/`: the new `test_router_result_partition.py`,
    `test_router_result_writer.py`, `test_router_operation_projection.py` and
    `data/combine_contract/candidate_result_partition.json`; the approved
    `test_router_result_reader.py` at blob `db47823a0754296367aff406cfd29c65cccc3f72`.
  - This ledger.
  - `.claude/test-change-approvals/OME-2101.json` records the exact prior-test approval.
  - `docs/tasks/2026-12-02-c15-engine-result-writer.md` tracks the issue status.
- **Gates:** the Engine checks passed on Python 3.13.11 and 3.12.9 (Ruff, Pyright, layering,
  and the full pytest suite with at least 80% coverage). The repository gates also passed.
  The branch-bound append-only check verifies the exact approved prior-test transition.
- **Delivery:** [#2210](https://github.com/ScreamingFace/screamingface/pull/2210) squash-merged on
  2026-12-02 as `5be8626dc`. The landed tree equals the independently approved 14-path revision.
  Engine checks on Python 3.12 and 3.13, EventStream conformance, Helm render, image builds, Client
  SDK checks on Python 3.12 and 3.13, E2E replay, CodeQL and mirror status passed.
- **Deviations:**
  - v2 means Router data, not any Router key: a `null` key alone is refused under both contracts,
    which is the SDK reader's verdict on every row of the shared corpus.
  - A validated `CandidateResult` already refuses a non-finite number in every field, so one
    reaches a Case only through a later unvalidated update (`model_copy`); the tests poison Cases
    that way. The scorer's `CandidateScore` is the one input nothing validates before the finish:
    without a check of its own, its non-finite number met `CandidateResult`'s generic validation
    error first. So both finishes call one check after choosing the contract and before building
    any `CandidateResult`: it refuses by name a non-finite number in the scorer's `score`,
    `metrics` and named scores, and, parked, in a Case's wire JSON. A held v2 finish also walks
    its whole payload (a v1 finish dumps none before delivery), and the strict v2 encoder is the
    backstop. A Router-free result keeps today's validation error.
  - The stored-schema rule, the named error and the non-finite walk live in the new
    `result_contract.py`, so both finishes share one rule and `result_builder.py` stays within
    450 lines.
  - `NonFiniteRouterResultError` is a `ValueError`, so the aggregate endpoints report it as
    `benchmark_unavailable`, like any other refusal of a finished result.
- **Open seams (reported, not widened here):**
  - `benchmarks/medxpert/runtime.py` rebuilds its first-turn operations without `router`,
    `combine` or `decision`, so a Router in that turn would not reach the stored result.
  - No production caller passes `router_definitions` to the builder yet; the input is optional.
  - Grading accounting is reconciled after the marks are taken; accounting holds integers and
    text, and the strict v2 encoder still refuses anything non-finite.
  - The Client SDK's half of the shared corpus is its own leaf. Already on `main`: the SDK refuses
    a Router-free body with no `schema` inline but accepts it from disk; the Engine reads a
    repeated `router` key as its last value (a last `null` is refused under both contracts).
- **Activation:** HOLD. Nothing advertises or activates the writer; the legacy audit and the
  reader qualification stay before activation.

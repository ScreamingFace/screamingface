# OME-1243 — Score locks for two imported Benchmarks, from one paid recording

Status: **approved by the owner, 2026-12-24** · ticket OME-1243 (parent OME-1206) ·
ledger `docs/work/2026-12-20-OME-1243-imported-board-goldens.md`

## TLDR

An **imported Benchmark** is an inspect eval copied into ScreamingFace (`inspect-<key>`). A
**golden** is a recorded paid run that CI replays for free and compares on five locks
(expression sha, Case statuses, failure codes, coverage, score).

The rule that must hold: a change to the import wrapper or to grading that moves an imported
Benchmark's score turns CI red.

Today no imported Benchmark has a golden in the board lane. This unit adds two, one per
grading kind: `inspect-paws` (free text, exact match) and `inspect-commonsense_qa` (multiple
choice), 50 Cases each, one cheap model. The owner makes one paid recording; everything else
is prepared and checked without spend.

## Verified against code (origin/main at `18b90a976`)

- Board-lane goldens exist for four Benchmarks only: `draco-3pass`, `gdpval-text`,
  `healthbench-worst30`, `ifeval` (`packages/screamingface/tests/e2e/fixtures/goldens/`).
  None is an `inspect-*` id. `BOARDS` in `tests/e2e/test_boards.py:51` lists six ids, none
  imported.
- The five-step onboarding is documented in `tests/e2e/README.md`. Step ② is "add the id to
  `BOARDS` and to `_ASSET_BUNDLE`" in two files (`test_boards.py:64`,
  `fixtures/slice_snapshot.py:128`); the lane then skips loudly until fixtures exist.
- The fresh-recording bless (`just e2e-bless-fresh <board> <dump> <report> <candidate>`,
  `justfile:127`) takes a `model` candidate as well as a corrective loop
  (`slice_snapshot.py:463`, `fresh_candidate`). A dump recorded through the current gateway
  needs no re-key.
- `test_boards` starts the Engine with the `inspect` extra (`harness/stack.py:55`). The
  imported Benchmarks need the `benchmarks` extra, which carries `inspect_evals`; a separate
  stack exists for that (`harness/inspect_stack.py`, `inspect_replay_stack`), used by the
  fusion and reducer lanes.
- Two lanes over the imported Benchmark `inspect-gsm8k` already exist and skip loudly, because
  their paid recordings were never made: `inspect-gsm8k-fusion` (`fixtures/fusion_lane.py`)
  and `inspect-gsm8k-vote` (`fixtures/reducer_lane.py`). They pin fusion shapes, not a
  Benchmark's score kind, and they do not cover a multiple-choice Benchmark.
- CI (`.github/workflows/screamingface-e2e-replay.yml`) prepares a fixed list of bundles
  (`gdpval-text draco draco-3pass healthbench-worst30 ifeval`) and prepares `inspect-gsm8k`
  only when one of its goldens is committed (`:91`).
- A snapshot carries `key_hash`, `prompt_hash` and `response_json` per cache row
  (`reducer_lane.py:158`): model replies and hashes, not the dataset's question text.
- Rows: `paws` 8,000 Cases, licence "other", cleared by the owner on 2026-10-06
  (`prepare.py:1006`); `boolq` 3,270 Cases, `cc-by-sa-3.0`, "not on the cleared list, owner to
  confirm" (`:1025`); `commonsense_qa` 1,221 Cases, `mit` (`:989`).
- No imported row offers the Corrective Loop's check: `with_check_surface` defaults to False,
  and only IFEval sets it (`benchmarks.py:123-130`, owner rule 2026-10-07, OME-1513).
- The blocker named in the ticket, OME-1237 (imported Benchmarks on the deployed Engine), is
  Done.

## Differs from the ticket

1. **The corrective-loop clause is dropped** (owner, 2026-12-20). The ticket wants
   `corrective_loop` shown on a free-text imported Benchmark through its check. Since
   2026-10-07 no imported row carries that check, and IFEval already has a recorded
   corrective-loop golden at `limit=50`. That golden stays the evidence.
2. **PAWS, not BoolQ.** The ticket says "paws or boolq". BoolQ's licence is not on the cleared
   list; PAWS is.
3. **"2-3 Benchmarks" is two.** One per grading kind is what the two score locks need.
4. **The Candidate is one model** (owner, 2026-12-20), not a fusion.
5. **"Only 3 of 10 imported Benchmarks ever ran live" is out of date.** The Paid Benchmark
   Smoke (OME-1500) runs 2 Cases of every Benchmark on a button press. It fails on a broken
   pipe, never on a score, so it is not a score lock.

## Design

Two PRs, one ticket.

**PR 1 — preparation (no spend, no fixtures).**

- Register `inspect-paws` and `inspect-commonsense_qa` in `BOARDS` and both `_ASSET_BUNDLE`
  maps. An imported id replays on the Engine with the `benchmarks` extra; how `test_boards`
  and the bless tool pick that stack for an `inspect-*` id is decided in the plan.
- CI: prepare each of the two bundles only when its golden is committed, as `inspect-gsm8k`
  is today, so PR 1 adds no download to CI.
- `tests/e2e/IMPORTED-BENCHMARKS.md` (new): the owner's exact recording commands for the two Benchmarks, and the
  candidate file.
- Contract tests (no docker, no keys): both ids resolve a bundle in both maps; the lane skips
  with "no recorded fixtures yet" for them; a `model` candidate file for the chosen model
  parses.
- Done when: the e2e lane lists both Benchmarks as skipped with that reason, and every
  existing golden still replays.

**Owner step — the paid recording.** Run each Benchmark once at `limit=50` with one model
through a gateway with the request cache on, keep `report.export()` and the cache dump
(README step ③). About 100 model calls, no judge calls (both Benchmarks are graded without a
judge). Proposed model: `openrouter/mistralai/ministral-3b-2512`, the first member of the
IFEval golden.

**PR 2 — bless and commit.** `just e2e-bless-fresh` for each Benchmark; commit the two
snapshots, manifests and goldens. Done when `test_boards[inspect-paws]` and
`test_boards[inspect-commonsense_qa]` are green in CI with no keys. Then update OME-1116's
close comment and check off the parent's slice 1.

Out of scope: the two `inspect-gsm8k` lanes, any Engine row or revision, any other imported
Benchmark, the Paid Benchmark Smoke.

## Verified on 2026-12-24 (after approval, no spend)

- Both bundles prepare locally with no token: `inspect-paws` 8,000 Cases, `inspect-commonsense_qa`
  1,221 Cases.
- A local Engine synced with the `inspect` extra only (what `harness/stack.py` starts) serves
  both: `inspect-paws` revision `8f4e0e9c0864a6e7`, `inspect-commonsense_qa` revision
  `5b968b3e1fd93280`. The `inspect` extra carries `inspect_evals`; `benchmarks` adds only what
  a preparer needs. So `test_boards` and the bless tool need no change to shared harness code.

## Not verified

- That either Benchmark runs a Case end to end; that needs a model call, which is the
  recording.
- The cost of the recording. The call count is computed (2 x 50 Cases x 1 call); no price was
  looked up.
- That the chosen model is still served on OpenRouter under that id.
- That committing model replies to PAWS and CommonsenseQA questions is acceptable under their
  licences; the snapshot holds replies and hashes, not the questions, as read from the dump
  query only.

## Known limitations

- 50 Cases are an agreed acceptance bar, not a full-dataset score.
- A deliberate change to either Benchmark's revision needs a new paid recording.

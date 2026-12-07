# OME-1410 — Two bump guards: upstream comparability version and scorer-source hash

**Status: DRAFT, not approved.** No implementation before the owner approves this spec.
Ticket: OME-1410 (parent OME-1299). Owner ask, 2026-12-07: "a short spec for the two parts
of OME-1410 that need no design session (comparability-version test, scorer-source hash check)".
Facts below were checked on `origin/main` at `b2dcc5034` with the Engine's `inspect` extra
installed (`inspect-ai==0.3.263`, `inspect-evals==0.20.0`). Unchecked points say "assumption".

## Problem

A bump of inspect-ai or inspect-evals changes `pinned_inspect_packages()`, which every
imported fingerprint hashes, so every fingerprint literal turns red at once. Nothing tells the
developer which of them really changed. Published ids are hand-set since OME-1610, so the
version string is the only thing that notices an upstream scorer edit (Khoa's comment on
OME-1410). These two checks narrow "everything moved" to "these Benchmarks may have changed".

## What already exists (verified)

- Layer 1 is done: `set -o pipefail` in `.github/workflows/screamingface-engine-tests.yml`
  (lines 260-277, 357-360), guarded by `tests/unit/test_workflow_test_pipes_pipefail.py` (OME-2103).
- Fingerprint = sha256 of `*pinned_inspect_packages()` + `revision_pins` + protocol constants
  (`single_shot.py`, `single_shot_benchmark`, lines ~637-686). Pinned per key in
  `tests/unit/inspect/test_benchmark_fingerprints.py` (`_FINGERPRINTS`, coverage test).
- Every one of the 100 `BENCHMARKS` rows sets `published_revision`; `just engine
  benchmark-bump <key>` runs `scripts/benchmark_bump.py` (prints, never writes).
- Cases are sealed: `_task_replay_pins` hashes `case_digest=` from the declaration, and
  `task_replay.py:327-328` refuses to serve Cases whose computed digest differs. So a bump that
  changes prompts or Cases already fails at image build (needs network; not a unit test).
- `scorer_source_pins` (`local_tasks/__init__.py`) hashes only OUR scorers beside an
  inspect_evals Task. It skips any reference starting with `inspect_ai.` or `inspect_evals.`
  (`INSPECT_PREFIXES`): "inspect's own scorers ride `inspect-ai==<version>`". `task_source_pin`
  likewise returns `()` for `inspect_evals.` Tasks.
- `source_digest(package_dir)` already hashes every `.py` under a directory in sorted posix order.

**So today an upstream scorer's code is covered by the version string only.** Of 100 rows,
72 are graded at least partly by upstream code, from 14 package directories:
`inspect_ai/scorer` (45 rows) and 13 `inspect_evals/<eval>` dirs (lab_bench 8, sad 5, ...).

## Scope

- **D1** — comparability-version test (ticket layer 2).
- **D2** — upstream scorer-source hash test.

Out of scope: the bump report (layer 3 rebuild/diff, layer 4 regrade), the paid smoke
(layer 5), `datasets`/pdf pins, the revision-hash design question, lifting the Dependabot hold.

## D1 — comparability-version table

Evidence: the installed `inspect_evals` ships 206 `*/eval.yaml` files. Each internal eval has
`version: "<int>-<letter>"`, parsed by `inspect_evals.metadata.TaskVersion` into
`comparability_version` and `interface_version` (e.g. `gsm8k/eval.yaml`: `version: "2-A"`).
All 77 rows whose Task is `inspect_evals.*` resolve to an `eval.yaml` with a version (46
distinct evals). Three local Tasks grade with an inspect_evals scorer (worldsense, stereoset,
hle_diamond); D1 covers them too via the scorer's eval dir. Total: 80 rows.

- New file `tests/unit/inspect/test_upstream_comparability.py` with
  `_COMPARABILITY: dict[str, str]` = Benchmark key → full version string (`"gsm8k": "2-A"`).
- The test locates `inspect_evals/<eval>/eval.yaml` with `find_spec` (no eval import, same
  invariant as `task_source_pin`) and reads it with `yaml.safe_load`. Not
  `load_eval_metadata`: an upstream API change must not break the guard itself.
- A missing file, missing field or a value not matching `^\d+-[A-Z]$` fails loudly: "the guard
  cannot read upstream's version", never a skip.
- Coverage test: the table's keys equal the rows whose Task or grading reference starts with
  `inspect_evals.` (no missing, no stale row).

## D2 — upstream scorer-source table

- New file `tests/unit/inspect/test_upstream_scorer_sources.py` with
  `_SCORER_SOURCES: dict[str, str]` = package dir relative to site-packages
  (`"inspect_ai/scorer"`) → `source_digest(dir)`. 14 entries, not 72: one package edit is
  one red line, and the message lists the Benchmark keys it grades.
- Directory = the parent of the module each reference names, the same rule as
  `_package_dir` in `local_tasks/__init__.py`. Reuse `source_digest`; no new hashing.
- Coverage test: every `grading_references(spec)` entry under `INSPECT_PREFIXES` maps to a
  table entry; no stale entries.
- Not added to the fingerprint: the fingerprint already moves on every bump through the
  version strings, so it would add no signal (see Q2).
- Stability: both wheels are `py3-none-any`; the digest covers `.py` source bytes and
  relative paths, not bytecode, so it is the same across OS and Python version. Assumption:
  every installer writes wheel files byte for byte (uv does; editable or sdist installs untested).

## What a developer sees on a deliberate bump, and does

D1 red: `gsm8k: inspect_evals declares 2-A -> 3-A. The comparability number rose: upstream
says results are no longer comparable. Treat this as an exam change: run just engine
benchmark-bump gsm8k (owner sign-off). Only the letter changed: update this literal.` The
message prints the exact replacement line.

D2 red: `inspect_ai/scorer source moved (a788c230... -> ...). Grading of these 45 Benchmarks may
have changed: [...]. Read the upstream diff for this directory. Same grades: update this
literal and the fingerprint literals. Changed grades: just engine benchmark-bump <key>.`

Both literals change only in a PR that also moves the pins, so review sees them next to the bump.

## What these checks do NOT catch

- Whether a grade actually changed: D2 says "code moved", not "grades moved". That is layer 4.
- Upstream code a scorer calls outside its own directory (`inspect_evals/utils`,
  `inspect_ai/_util`, `inspect_ai/model`), and upstream helpers that OUR Named-Deviation
  scorers import (e.g. from `inspect_ai.scorer`). See Q1.
- Case or prompt changes: the Case Digest guard at image build does that, not these tests.
- `datasets`, Pillow, pypdf or other dependency effects; local Tasks' own code (already pinned).
- Upstream forgetting to raise its comparability number: D1 trusts upstream's promise.

**Dependabot:** the ticket's acceptance 3 lifts the inspect hold "only once 1 and 2 exist",
where 2 is the bump report over all published boards. D1 and D2 are not that report, so after
them the hold stays (`.github/dependabot.yml`, comments "Remove when OME-1410 ... lands").

## Open questions for the owner

1. **Q1 — how far D2 hashes.** (a) The scorer's package dir only (recommended: reuses
   `source_digest`, 14 entries, simple). (b) Also a fixed list of shared dirs
   (`inspect_evals/utils`, `inspect_ai/_util`) as extra entries. (c) A transitive import walk
   (AST) per scorer: widest, but brittle and noisy across versions.
2. **Q2 — drop the version strings from the fingerprint once D2 exists?** (a) No, keep (recommended
   here: changing it moves no published id but rewrites ~100 literals and is the ticket's
   design-session question). (b) Yes, in a follow-up after the design session.
3. **Q3 — D1 granularity.** (a) Pin the full `"2-A"` (recommended: letter changes are rare and
   cheap to accept). (b) Pin the comparability number only, ignore the letter.

## Tests to write first (RED before the tables exist)

- D1: a temp `eval.yaml` with `3-A` against a table saying `2-A` fails with the key and both
  values; a missing `version` fails with the "cannot read" message; coverage test fails on a
  missing and on a stale key.
- D2: a temp package dir with a one-byte edit fails and lists the keys it grades; coverage test
  fails on an unpinned upstream scorer reference and on a stale entry.
- Then fill both tables from the installed versions; the real-catalogue tests go green.

## Acceptance

1. Both test files run in the inspect lane (`tests/unit/inspect`) and are green on main's pins.
2. Swapping in `inspect-evals==0.21.0` locally (no paid calls) turns them red, naming
   the affected keys. Assumption: 0.21.0 raises at least one version or edits a scorer used here.
3. Each failure message states the update path above and points to the published-revision rule
   in `docs/adding-an-imported-benchmark.md`.
4. No published id, fingerprint literal or Dependabot entry changes in the PR.

# OME-1410 — Plan: comparability-version and upstream scorer-source tests

Spec: `docs/spec/2026-12-07-ome-1410-bump-guards.md` (decisions Q1-Q3 recorded 2026-12-07).
**Status: DRAFT. No code until the owner approves this plan.**
One PR, tests-first, Engine only. Paths below are under `apps/screamingface-engine/`.

## Files

- `scripts/upstream_pins.py` (new): computes both tables from the installed packages and
  prints them as paste-ready Python dicts. Writes no files, like `scripts/benchmark_bump.py`.
  - `comparability_table() -> dict[str, str]`: key → full `version` from
    `inspect_evals/<eval>/eval.yaml`, for every row whose Task or grading reference starts with
    `inspect_evals.`. Located with `find_spec`, read with `yaml.safe_load`, never imported.
  - `scorer_source_table() -> dict[str, str]`: package dir relative to site-packages →
    `source_digest(dir)`, for every `grading_references(spec)` entry under `INSPECT_PREFIXES`.
  - `graded_by(dir) -> list[str]`: the keys a directory grades, for failure messages.
  - Unreadable `eval.yaml`, missing `version`, or a value not matching `^\d+-[A-Z]$` raises.
- `tests/unit/inspect/test_upstream_comparability.py` (new): `_COMPARABILITY` literal (80 rows).
- `tests/unit/inspect/test_upstream_scorer_sources.py` (new): `_SCORER_SOURCES` literal (14 dirs).
- `tests/unit/inspect/test_upstream_pins_script.py` (new): the script's own unit tests.
- `justfile` (Engine): recipe `upstream-pins`, running
  `uv run --isolated --extra inspect python scripts/upstream_pins.py`.
- `docs/adding-an-imported-benchmark.md`: two lines in "Changing a Benchmark's published
  revision" naming the two tests and the recipe.
- `CHANGELOG.md` (Engine): one line, if the stack's convention asks for test-only changes
  (assumption; check at implementation).

The tests load the script with `importlib.util.spec_from_file_location`, as
`test_benchmark_bump.py` already does. No change to `src/`, fingerprints, published ids,
CI workflow or `.github/dependabot.yml`.

## Tests (RED first, in this order)

`test_upstream_pins_script.py`, on temp dirs and stub rows, no real catalogue:
- `test_reads_the_full_version_string` — a temp `eval.yaml` with `version: "3-A"` gives `"3-A"`.
- `test_missing_version_refuses` / `test_malformed_version_refuses` — raises, names the file.
- `test_one_byte_scorer_edit_moves_the_digest` — the digest of a temp package changes.
- `test_main_prints_paste_ready_dicts` — output `exec`s into two dicts equal to the tables.

`test_upstream_comparability.py`:
- `test_upstream_comparability_is_pinned[key]` (parametrized) — computed == pinned. The message
  names both values, says whether the number or only the letter moved, and gives the path:
  number rose → `just engine benchmark-bump <key>` with owner sign-off; letter only → update the
  literal. It prints the replacement line.
- `test_every_upstream_row_is_pinned` — table keys == computed keys (no missing, no stale).
- `test_the_table_is_not_empty` — `len(_COMPARABILITY) >= 80`.

`test_upstream_scorer_sources.py`:
- `test_upstream_scorer_source_is_pinned[dir]` — computed == pinned; the message lists
  `graded_by(dir)`, says "code moved, not proof grades moved", and gives both paths.
- `test_every_upstream_scorer_dir_is_pinned` — coverage, as above.
- `test_the_table_is_not_empty` — `len(_SCORER_SOURCES) >= 14`.

## First generation and updates

- First time: `just engine upstream-pins`, paste both dicts into the two test files, review.
- Deliberate bump: change the pins, run the inspect suite, read the red tests, then
  `just engine upstream-pins` and paste the new literals. A rising comparability number or a
  moved scorer dir with changed grades goes through `just engine benchmark-bump <key>`.
- The fingerprint literals still all move on a bump (Q2); this PR does not change that.

## CI: no silent skip (verified)

- `.github/workflows/screamingface-engine-tests.yml`, step "Run the inspect suites with the
  inspect extra": `set -o pipefail`; `uv run --extra inspect pytest -q -rs tests/unit/inspect`;
  fails the job if the output contains `could not import` or `no tests ran`.
- `tests/unit/test_inspect_suite_location.py` fails the extra-less lane if a file that
  importorskips the inspect packages lives outside `tests/unit/inspect/`.
- The plan relies on both and adds: all new files sit in `tests/unit/inspect/` and use only the
  module-level `importorskip` for `inspect_ai` / `inspect_evals`; no other `skip`, `skipif` or
  `xfail`. The non-empty tests fail if a table or the catalogue scan comes back empty, so an
  empty parametrize (which pytest reports as a skip) cannot pass.

## Gates

- `just engine upstream-pins` runs and matches both literals.
- `uv run --extra inspect pytest -q -rs tests/unit/inspect`: green, zero skips in the new files.
- The Engine stack's `gates:` in `.claude/sdlc.local.md` (ruff check, ruff format --check,
  pyright, `check_layering.py`, pytest with coverage) via `run_gates.py`.
- Local check of acceptance 2: in a throwaway venv, `inspect-evals==0.21.0` turns the tests red
  with named keys. Assumption: 0.21.0 installs beside our inspect-ai pin; if not, use the
  inspect-ai version it needs. No paid calls, no dataset downloads.

## Out of scope

The bump report (rebuild/diff, regrade), paid smoke, `datasets`/Pillow/pypdf pins, dropping the
version strings from the fingerprint, lifting the Dependabot hold, hashing shared upstream dirs.

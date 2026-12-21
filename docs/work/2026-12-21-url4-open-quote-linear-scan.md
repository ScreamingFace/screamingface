---
ticket: OME-2211
stack: url4
status: in_progress
started: 2026-12-21
finished:
---

# OME-2211-url4-open-quote-linear-scan -- Linear-time unterminated-quote scanning in packages/url4

## Intent

Eliminate quadratic (`O(n^2)`) rescanning after an unterminated single quote across
`packages/url4` scanners (`packages/url4/src/url4/core/_scan.py` and
`packages/url4/src/url4/dag/_remote_walk.py`) so deeply escaped malformed inputs and long valid
prose expressions containing apostrophes scan in linear time while preserving 100% existing URL4
grammar, AST, DAG, and public API semantics (`docs/plan/2026-11-16-router-recipe-extension.md`
section 10).

## Planned changes

- `packages/url4/src/url4/core/_scan.py`:
  - Maintain a per-scan local `closes` boolean in `iter_top_level`, `balanced_braces`,
    `balanced_body`, `find_unquoted`, and `iter_non_string_chars` so an unterminated quote run
    never rescans the tail or suffers cross-scan eviction under interleaved generator consumption.
  - Add a `threading.local` open-tail record for `skip_quoted` multi-call loops
    (`grammar._parse_bare`, `render._braces_end`, `_splitters._depth0_opener`) matching identical
    `str` objects (`is`), eliminating repeated `O(n)` tail rescans without cross-thread eviction
    while preserving exact output and exception behavior (including negative start indices).
- `packages/url4/src/url4/dag/_remote_walk.py`:
  - Stop `_QUOTE_RUN` matching in `_unquoted` on the first failed match while preserving `re.DOTALL`
    single-quote blanking semantics and cross-package private import boundaries.
- `packages/url4/tests/unit/test_scan_open_quote_tail.py` and
  `packages/url4/tests/regressions/test_open_quote_linear_time.py` (new, append-only; 0 edits to
  existing tests):
  - Add bounded-read `_CountingStr` checks, interleaved-generator and multi-thread linear-work
    regressions, exhaustive parity checks (including negative starts), `N=8000` escaped-quote and
    apostrophe-prose linear bounds, and `screamingface_engine` `inspect_execution_carriers`
    compatibility checks.
- `docs/work/2026-12-21-url4-open-quote-linear-scan.md` and
  `docs/tasks/2026-12-21-OME-2211-url4-open-quote-linear-scan.md`.

## Test plan

- Full `packages/url4` gate matrices on Python `3.12.9` and `3.13.11` (`uv lock --check`,
  `ruff check`, `ruff format --check`, `pyright`, `check_suppressions.py`, `check_module_size.py`,
  and `pytest --cov=url4 --cov-fail-under=95 -q`).
- Compatible `apps/screamingface-engine` checks exercising `url4` (`inspect_execution_carriers`).
- Repo gates (`uv run .claude/scripts/run_gates.py repo --base origin/main`,
  `python3 .claude/scripts/check_mirror_status.py`, `git diff --check origin/main`).

## Acceptance

- All `packages/url4` gates on Python `3.12.9` and `3.13.11`, Engine compatibility checks, repo
  mirror/gate checks, and CI (`url4-tests.yml` + `screamingface-engine-tests.yml`) pass with zero
  public API, grammar, AST, DAG, or existing-test changes.

## Outcome (fill at the end -- required before COMMIT)

- Passed full `packages/url4` gate suites on both Python `3.13.11` and Python `3.12.9`
  (`uv lock --check`, `ruff check`, `ruff format --check` across 336 files, `pyright` with 0 errors,
  `scripts/check_suppressions.py` total 3 within baseline 3, `scripts/check_module_size.py` within
  baseline, and `pytest --cov=url4 --cov-fail-under=95 -q`: `3807 passed, 17 xfailed`, coverage
  `98.92%` on Python `3.13.11` and `98.91%` on Python `3.12.9`).
- Passed Engine compatibility suite against the candidate `packages/url4/src` on Python `3.12.9`
  (`pytest -p no:cacheprovider -rfE tests/unit/test_chat_router_recipe.py
  tests/unit/test_router_prepared_root.py tests/unit/test_router_run_declarations.py
  tests/unit/test_router_replay_manifest_run.py`: `153 passed`).
- Confirmed zero changes to existing tests, URL4 grammar, AST, DAG, or public API surface; exact
  mirror/repo gates verified before commit.

---
ticket: OME-2041
stack: screamingface
status: in_review
started: 2026-11-26
finished:
---

# OME-2041-client-author-website — accept a validated website + display_name per author in submit()

## Intent

`submit(..., authors_metadata=...)` already lets a caller stuff ANY key into one author's
metadata dict, sent through unvalidated. This unit gives `website` and `display_name` first-class
treatment in the client's own shape-check layer (`_scoreboard/credit_metadata.py`):

- `display_name` is accepted and mapped onto the already-known `full_name` key before the
  payload is built (sending both is refused — ambiguous which wins).
- `website` is validated as an absolute http(s) link — same shape rules as the existing
  `paper_url` validator in this package (`_scoreboard/leaderboards.py`'s `_paper_url`, itself
  mirroring the Scoreboard's `validate_paper_url` in
  `apps/scoreboard/src/scoreboard/scores/credit_metadata.py`): http/https only, a host, no user
  info, no control characters or whitespace, length capped at 2048 (matching the existing
  `_MAX_PAPER_URL_LENGTH`/`PAPER_URL_MAX_CHARS`).

This is the client-sf half of a cross-cutting pair (OME-2015 is the scoreboard-side sibling —
storage/API/portal rendering of the same fields). Independent, no ordering dependency; the
Scoreboard already accepts arbitrary `authors_metadata` keys today.

Out of scope (per ticket): account-level default profile (no server-side account concept yet).

## Planned changes

- `packages/screamingface/src/screamingface/_scoreboard/credit_metadata.py` — add
  `validate_author_website`; change `authors_metadata_value` to route each author's entry
  through a new `_author_profile` helper that maps `display_name`→`full_name` (refusing both)
  and validates `website` instead of treating it as an opaque scalar. `paper_metadata_value` is
  unchanged (the ticket scopes this to per-author metadata only).
- `packages/screamingface/tests/test_submission_author_profile.py` (new) — RED tests for the
  new behavior.

## Test plan

- `display_name` is sent as `full_name` on submit and edit.
- Sending both `display_name` and `full_name` for one author raises `ValueError` before any
  HTTP call, on both submit and edit.
- A valid `website` is sent through unchanged.
- A non-string `website` raises `TypeError`; a bad-shaped `website` (bad scheme, no host, user
  info, control char, whitespace, over the length cap) raises `ValueError` before any HTTP call,
  on both submit and edit — mirroring the existing `_REFUSED_LINKS` cases for `paper_url`.
- Existing `authors_metadata` shape tests (unknown key, non-mapping entry, non-string author
  key, `None` value) stay green unmodified — this change must not touch their behavior or
  error messages.

## Acceptance

- `submit()`/`edit()` accept `display_name` and `website` per author, validated client-side,
  with `display_name` landing in the payload as `full_name`.
- All prior `screamingface` package tests remain green and unmodified.
- `uv run .claude/scripts/run_gates.py screamingface` is green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** matches plan exactly —
  `packages/screamingface/src/screamingface/_scoreboard/credit_metadata.py` (added
  `validate_author_website`, `_author_profile`; `authors_metadata_value` routes through it;
  `paper_metadata_value` untouched) and
  `packages/screamingface/tests/test_submission_author_profile.py` (new, 13 tests).
- **Commits:** `5306f43a6` — feat(screamingface): validate an author's website and accept
  display_name in submit(); then the ledger and mirror commit.
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface` — ALL GATES GREEN (append-only
  test check, ruff check, ruff format, pyright, pytest -n auto --cov=screamingface
  --cov-fail-under=95 (253 passed, prior suite + 13 new, all green and unmodified), node
  credit_refresh.test.mjs, check_notebooks.py, uv build, check_distribution.py).
- **Deviations:** none from the plan. One environment note: the local venv needed
  `uv sync --extra notebook` before `pyright`/the notebook gates would pass (matches
  `screamingface-tests.yml` CI, which runs the same sync step) — not a code change.

## Review round — 2026-11-30 (@HupBaHa, PR #2073)

### Planned changes

- `packages/screamingface/src/screamingface/_scoreboard/credit_metadata.py` — extract a shared
  `validate_http_url(value, label, *, max_length)` helper out of `validate_author_website`
  (Medium: duplicate http(s) link validator, byte-for-byte identical to `leaderboards._paper_url`
  apart from the label string and the length cap). Add it to `__all__`. Also: `_author_profile`
  currently routes a non-string `display_name` through the generic `_scalar()` scalar check
  (which accepts `str | bool | int | float`), so `display_name=42` silently becomes
  `full_name: 42` and fails only server-side naming `full_name` — confusing for a caller who
  typed `display_name`. Add an explicit string check on `display_name` naming the field the
  caller actually used.
- `packages/screamingface/src/screamingface/_scoreboard/leaderboards.py` — `_paper_url` delegates
  to the new `validate_http_url` (deferred local import, matching this file's existing style for
  `credit_metadata` imports in `_credit_fields`/`_edit_payload`). Drop the now-unused `urlsplit`
  from the top-level `urllib.parse` import (Ruff F401).
- `packages/screamingface/tests/test_submission_author_profile.py` (pure addition, file is new in
  this PR) — boundary tests: website length cap (2048 ok / 2049 raises), bare-`@` userinfo
  rejection, non-string `display_name` raising `TypeError` naming `display_name`, and a direct
  test of `validate_http_url` with a custom label/cap to prove it's genuinely parameterized.
- `packages/screamingface/README.md` — show `display_name` and `website` in the
  `leaderboards.edit(authors_metadata=...)` example.

### Test plan

- All existing tests in `test_submission_author_profile.py` and the rest of the package suite
  stay green and unmodified (append-only).
- New: website at exactly 2048 chars succeeds; 2049 raises `ValueError`.
- New: `https://@ana.example/` (empty userinfo, not absent) is rejected via
  `validate_author_website` — exercises the `username is not None` branch.
- New: `display_name=42` (non-string) raises `TypeError` mentioning `display_name`.
- New: `validate_http_url` called directly with a non-default label and max_length confirms the
  helper is parameterized, not hardcoded to the website case.

### Explicitly out of scope for this round (surfaced back to the user, not decided here)

- Whether round-tripping a legacy stored bare-domain `website` value through `edit()` should now
  raise client-side is a behavior question Dmitry raised — no validation-behavior change made.
- The 2048 (client) vs 500-char (server) cap mismatch — expected per Dmitry's own comment, until
  sibling PR #2075 lands. No action.
- "Keep the task mirror In Review until merge" — process note, no code change (ledger `status`
  set to `in_review` above to match).

### Outcome

- **Actual files:** matches plan — `credit_metadata.py` (new `validate_http_url`, delegating
  `validate_author_website`, the `_author_profile` `display_name` type check),
  `leaderboards.py` (`_paper_url` delegates; `urlsplit` dropped from the import line),
  `test_submission_author_profile.py` (4 new tests, append-only), `README.md` (example updated).
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface` — ALL GATES GREEN (append-only
  test check, ruff check, ruff format, pyright, pytest -n auto --cov=screamingface
  --cov-fail-under=95, node credit_refresh.test.mjs + analytics-colab.test.cjs,
  check_notebooks.py, uv build, check_distribution.py). `test_submission_author_profile.py` went
  from 37 to 41 tests (all prior tests unmodified); the full `_paper_url`-adjacent suite
  (`pytest -k paper_url`) stays green after the delegation.
- **Deviations:** none from the plan.
- **Merged `origin/main` first** (branch was ~77 commits behind): `git fetch origin main` +
  `git merge origin/main --no-edit`, clean, no conflicts.

## Review round — 2026-12-01 (independent review)

### Finding

An independent review confirmed a real, PR-introduced behavior change: on `main` today, a stored
`authors_metadata` entry can hold an arbitrary `website` string (e.g. a bare domain, no scheme)
because the board currently treats `website` as an unvalidated, free-form text key up to 500
characters. This PR's `validate_author_website`/`_author_profile` now validate `website`,
`display_name` vs `full_name`, and `display_name` length strictly on the client. A caller who
reads back an existing score with one of three legacy shapes already stored —  a non-http(s)
`website`, both `display_name` and `full_name` set, or a `display_name` 201–500 characters long —
and round-trips that `authors_metadata` object unchanged through `leaderboards.edit(...)` now
gets a client-side `ValueError` where the same call used to succeed on `main`.

### Decision

Filip (ticket owner) reviewed the finding and decided to **accept it as an intentional, known
tightening**: ship as-is, record it, do not block the merge, do not sequence this behind OME-2015
or an audit of prod data first, and do not change validation behavior to grandfather old stored
values. Recorded here per that decision; no code-behavior change made. A plain-language note of
this was added to the module docstring in `credit_metadata.py` (see the "KNOWN BEHAVIOR CHANGE
(OME-2041, accepted)" paragraph) so a future reader hits the explanation before the `ValueError`.

### Outcome

- **Actual files:** `credit_metadata.py` (module docstring only — one new paragraph documenting
  the accepted behavior change; no validation logic touched) and this ledger.
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface` — ALL GATES GREEN (docstring-only
  change; no test behavior affected).
- **Deviations:** none — documentation-only follow-up, no migration or grandfathering path added,
  no validation logic changed, per the user's explicit instruction for this round.

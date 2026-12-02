---
ticket: OME-1991   # leaf under OME-1504
stack: scoreboard
status: in_progress
started: 2026-11-18
finished:
---

# hubspot-submission-sync — record each leaderboard submitter on the HubSpot SOTA pipeline

## Intent

The partnerships, outreach and business development team needs to see who is active on the
leaderboard, so they can support people, amplify results and offer compute credits (Irina,
meeting 2026-11-18). Every new submission from an outside submitter should reach HubSpot
without anyone moving cards by hand: find or create the contact by email, find or create the
person's card on the 😱 SOTA pipeline, and move it through Submission 1/2/3, or to SOTA when
the result is on the Pareto frontier. Epic: OME-1504.

## Inputs

- Meeting Irina and Filip, 2026-11-18 (Gemini notes): contact by email, name "Unknown" when
  not known, one card per submitter, a Leaderboard entry URL on the card. Imports from other
  leaderboards are deferred to next quarter. Stephen's identity provider will later replace
  "Unknown" names.
- Bennett's rules (group DM, 2026-11-18 14:04): match contacts on email and create only if
  none exists; update the person's existing SOTA card rather than create one (Admissions
  creates cards for grantees); write only to 😱 Leaderboard entry, 😱 Submissions and the
  Submission 1/2/3 → SOTA stages; never overwrite a hand-typed value; test on a dummy record
  and delete it after. The API key ("HubSpot: ScreamingFace Leaderboard sync", contacts and
  deals read/write) is in 1Password under screamingface-infra.

## Decisions (Filip, 2026-11-18)

1. **Outage tolerance:** a durable sync table and a polling job with retry and backoff. The
   submit path never calls HubSpot, so a HubSpot outage never fails a submission.
2. **What counts:** each distinct (board, recipe) is one submission. Reruns of the same recipe
   on the same board do not count.
3. **Frontier:** checked when the submission is processed. Stages only move forward; a card
   is never moved back when a result is later beaten.
4. **Who is skipped:** every `@openmined.org` identity, anything that is not an email, and an
   explicit list for internal people on other domains.
5. **Private boards:** left out of v1 (agreed with Claude's pushback: they exist to keep
   results unpublished, and sending them to HubSpot moves that data to a third party).
   Irina decides before the first private board gets a submission.
6. **Credentials:** the key goes to Azure Key Vault and reaches the pod through an
   ExternalSecret, like `scoreboard-db` (infra repo, `kubernetes/apps/sf-scoreboard`). Without
   a key the job runs dry.

## Evidence (prod, read-only, 2026-11-18)

Read-only transaction in `deploy/leaderboard` (`sf-scoreboard`) through firecall, aggregates
only: 448 score rows, 11 identities, all emails, none null. `openmined.org`: 3 identities, 359
rows, 320 (board, recipe) pairs. External: 8 identities on 7 domains, 89 rows, 52 pairs. No
row on a non-public board. One external submitter has 57 rows over 20 pairs, so counting rows
instead of pairs would move cards on reruns.

## Planned changes

Spec `docs/spec/2026-11-18-hubspot-submission-sync.md`; plan
`docs/plan/2026-11-18-hubspot-submission-sync.md` (files table there). Schema change: table
`hubspot_sync`, migration `0025_hubspot_sync.py` in the same iteration (S1).

## Test plan

Spec "Test plan" and plan "Order": rules without DB or network; the adapter against
`httpx.MockTransport`; the job against SQLite with a fake sink; the migration; both delete
paths with sync rows present.

## Acceptance

Written in the spec.

## Outcome (fill at the end — required before COMMIT)

- **Actual files (scoreboard PR):**
  - Model `scores/models/hubspot_sync.py` and migration `0025_hubspot_sync.py` (table only).
  - `crm/decisions.py` (rules), `crm/port.py`, `crm/hubspot.py` (adapter), `crm/dry_run.py`,
    `crm/settings.py` (`SCOREBOARD_HUBSPOT_*`, separate from the web `Settings`).
  - Job `hubspot_sync.py` (`python -m scoreboard.hubspot_sync [--dry-run]`).
  - Chart `templates/cronjob-hubspot-sync.yaml` and the `hubspotSync` values block (off by
    default; the SOTA pipeline and stage ids as defaults).
  - Tests: `tests/unit/crm/` (rules, adapter, settings and entry point),
    `tests/unit/test_hubspot_sync_job.py`, `tests/unit/test_migration_0025_hubspot_sync.py`:
    96 tests.
- **Commits:** the scoreboard commit on branch `hubspot-submission-sync`.
- **Gates:** `run_gates.py scoreboard` all green: append-only check, ruff, ruff format, pyright,
  the full pytest suite (2,339 collected) with coverage 92.75%, every portal Node suite. The 94
  rules, adapter and job tests also pass on a local Postgres 15. `helm template` renders the
  chart with the CronJob off, on with a Secret, and on without one (no token variable then).
  No prior test was edited.
- **Deviations:**
  - No token now means "count only", and `--dry-run` (with a token) reads HubSpot and logs the
    writes inside a rolled-back transaction. The spec had "runs dry without a key"; a dry run
    without reads cannot say what it would change.
  - A Dropped out card's rows are marked `sent` with reason `dropped_out`, not `skipped`, so they
    still count if the team brings the card back.
  - The one-to-one link to `scores` has no reverse relation (`related_name=False`): a prior test
    asserts every `Score` field reaches a read DTO, and the sync's bookkeeping must not change
    `Score`.
  - Settings errors hide their input (`hide_input_in_errors`): pydantic otherwise prints every
    value, the token included, into a crash log. Found by a test.
  - The delete paths needed no change: `delete_scores` and `purge_private_benchmark` already
    count what is left of the scores, and a test proves a delete with sync rows present.
  - Re-grade rows (#1896) are not excluded yet: `regraded_from_id` is not on `main`.

### Review of #1981 (Dmitry, 2026-11-20)

- Rebased on `main`, which took migration 0025 (`score_regraded_from`); the sync's migration is
  now `0026_hubspot_sync`.
- Visibility is checked again right before each person's HubSpot write: due rows on a board that
  went private become `skipped`/`private_board`, and only scores on boards public now count.
- Re-grades (`regraded_from_id` set) are skipped (`regrade`) and never counted.
- A filled card field is writable only when its newest history entry, by timestamp, is this
  private app's own write (`INTEGRATION`, `sourceId` = app id 62476090, read from HubSpot's
  token info). Every other source is kept; without an app id nothing filled is overwritten.
- Email shape: exactly one `@` and no whitespace.
- CronJob: the chart's pod and container security contexts, no service-account token.
- Not done as asked: an extra unique HubSpot deal property for idempotent creates. Every attempt
  re-reads the person's SOTA cards before creating, and a card is created together with its
  contact association, so a committed create whose response was lost is found and updated on
  the retry. A test pins it. Residual risk: HubSpot's association read lagging the create by
  more than the 5-minute backoff.
- Tests edited inside this PR (none on `main`): the adapter test's history entries now carry
  `sourceId` and `timestamp` (the old one encoded the looser rule), the migration test moved to
  0026, and the fake sink gained a lost-response mode.

### Second review of #1981 (Dmitry, 2026-11-20) and decision (Filip, 2026-11-23)

- Dmitry: (1) a stale association read can still create a second card; (2) the visibility
  re-check is not atomic with the HubSpot writes.
- Decision: accept both risks, recorded in the spec's "Accepted risks". Reply posted on #1981
  (issuecomment-7100137255). Added a warning against manual runs while the CronJob is on
  (`0f3b31a4a`).
- Checked before replying: the duplicate is caught on the next run (`_apply` refuses at two
  cards, tested); every run honours `next_attempt_at`, so no retry comes sooner than 5 minutes.
  Not verifiable: HubSpot's association read-after-write timing (no official guarantee; forum
  reports only).

### Merge (2026-11-23)

- Dmitry approved #1981 on `18d754e8e`, accepting both risks as v1 limitations, and corrected
  one claim: a duplicate card is not reliably caught on the next run (a successful retry marks
  the rows `sent`; it surfaces on the person's next submission or in an audit). Spec and plan
  corrected in a follow-up docs PR; duplicates are to be watched operationally.
- Merged as `de16e8e94` with one unrelated red check (Rust CodeQL, GitHub default setup: SARIF
  upload rate limit; GitHub does not allow re-running that run). Filip chose to merge.
- Infra handed to Stephen as OME-2002 (blocks OME-1991). Khoa's #2001 also adds a `0026`
  migration and must renumber.

### Logging and SOTA rule fixes before go-live (2026-11-26, #2074)

- The first prod dry runs logged no summary: the logger was named `__name__`, which is
  `"__main__"` under `python -m`, outside the configured `scoreboard` tree. Fixed name; a real
  run now logs each contact and card write, refusals and failures, with HubSpot ids and no
  email. A subprocess test runs the module the way the CronJob does.
- Irina (2026-11-26): an external submitter reached SOTA on gdpval-text but the dry run
  missed it. Rule B read the Client's `candidate_kind`, which labels their two-model runs
  `pipeline`. Decision
  (Filip, with Irina's "self fusion"): solo is a Recipe of one model node, anything else is a
  fusion, one model sampled and combined included. Read from the `_sf_recipe` JSON in the
  stored `url4_expression`, parsed with `url4` (PyPI pin `>=1.4.1,<2`, no Dockerfile change).
  `Score.models` was tried first and dropped: it lists each route once, so one model
  sampled 3 times plus a selector looked like one call.
- The existing SOTA tests were rewritten to build real url4 expressions instead of setting the
  label (Filip approved editing prior tests; gate run with `--skip-append-only`).
- Checked read-only against the public prod boards: all 432 entries on the 49 boards our
  submitters touch have a readable Recipe. SOTA: the two people flagged before stay, two more
  are added; the other 15 are unchanged.
- Known and accepted: a self-corrective run (one model revising its own answer) counts as a
  fusion; the first real run loads every unqueued score's expression at once (tens of MB at
  most).

### Dmitry's review of #2074 (2026-11-30) and the call-count rule (2026-12-01)

- Dmitry requested changes: (1) reading the `_sf_recipe` note's top `kind` accepts malformed,
  duplicate-key or incomplete notes and can durably set or suppress SOTA; (2) prior tests
  rewritten without an approval manifest, branch stale; (3) `set_last_active` not logged;
  (4) fixtures only for url4 1.4.1, not what the current writer emits.
- Tried and dropped: the Client's full decoder through a private seam (OME-2091, canceled). The
  `screamingface` package bundles the scoreboard, engine and gateway as its runtime, so the
  scoreboard cannot depend on it; a stored column filled by a separate job and a second
  validator in the scoreboard were also judged too many moving parts (Filip).
- Decision (Filip, 2026-12-01): count the model calls in the run's url4 and ignore the note.
  One model call is solo, more is a fusion; operator (`/ensemble`) and grading (`/benchmarks`)
  calls do not count; branch bodies and quoted sub-programs (corrective members) are opened;
  quoted text counts as a program only if it makes a call (url4 1.4.1 reads plain prose as a
  one-item expression). Read-only prod check: all 658 public entries read, the same four
  people qualify; one of them now first qualifies with a self-corrective ifeval run.
- Review points: approval manifest `.claude/test-change-approvals/OME-1991.json`; `main`
  merged in (merge commit, no force-push); `set_last_active` logged after HubSpot accepts it;
  seven real prod runs saved as fixtures under `tests/unit/data/recipe_shape/`. url4 2.0 is
  released in the repo but not on PyPI; the fixtures are the current Client's output.
- Found on the way, not fixed here: the Client's decoder rejects its own compile of a
  `SelfCorrective` whose model has no explicit prompt (`to_python()` fails too).
- Independent Opus review (2026-12-01): a model call written as a bare URL (`route?q=...`,
  a RelUrl) counted as zero, so a fusion could read as solo and a solo as unreadable; and an
  unreadable run silently left the solo references. Fixed: both call forms count; an absolute
  URL or remote node makes the run unreadable; while any ranked run on a board is unreadable,
  no fusion there is flagged and the job logs the board and count. Prod recheck: all 658 runs
  still read, no board withheld, same four people. Spec now states that a routed run counts as
  a fusion.

### Third review round (2026-12-02): three independent Opus reviewers

- No blocking issues from any of the three (classifier adversarial, sync job, tests and process).
- Fixed: a fail-closed verdict is no longer final. `sota_qualified` is None (undecided) when the
  score's own calls or any ranked run on its board cannot be read, and every run decides those
  rows again (`_recheck`); a sent row that now qualifies is queued again.
- Fixed: only operator (`/ensemble`) instructions, call inputs and branch bodies are opened as
  programs; a program needs an intent or must be one `route(input)!'prompt'` call, so a data
  value or prompt such as `/no_think` is never a call; an unparsable branch body fails closed;
  a url4 naming `candidate` twice is unreadable.
- Fixed: every HubSpot adapter failure reaches the job as a `CrmError` (`hubspot_bad_response`
  for a body it cannot read), so one person's odd record no longer stops the whole run;
  `kept_manual_value` is logged as the spec promised; an empty update is no longer logged;
  the parser-failure warning names the exception type only.
- Names of external submitters removed from tests, fixtures (recipe note names), spec and this
  ledger: the repo is public. Commit messages already pushed on the branch still carry two
  names; the squash commit message is written by hand at merge.
- Recorded as known limits in the spec: url4's fan-out reduce calls the Engine's default model
  without a visible route; `/route-answer` and `/classify` are counted as one call each; the
  url4 and score are the submitter's own, so the count stops honest mislabelling, not a
  submitter who forges a url4.
- Prod recheck: all 668 public entries read, no board withheld, the same four people.

### Fourth review round (2026-12-02): two independent Opus reviewers

- No blocking issues. Fixed all nonblocking findings:
  - The hold is narrower: only an unreadable ranked run scoring at least the fusion's own score
    holds the verdict; a fusion that loses to a readable solo is decided False. Before, a losing
    fusion held by any unreadable run could later be flagged once the stronger solo left.
  - An iteration whose rows do not come from an operator is unreadable: its body runs once per
    row, so three rows of one model read as solo.
  - `_mark` marks only the rows this run read, with the verdicts it read (overlapping runs).
  - The failure line names the cause's type (`hubspot_bad_response from KeyError`); refusals and
    failures are logged in a dry run too, so its reviewer sees who would be refused.
  - `kept_manual_value` lists both SOTA fields, which are written together; stale "decided
    once" comments in the model, decisions and module docstring fixed; a test pins that a
    re-check leaves a failed row's backoff alone.
- Each new guard is covered: 7 of 7 mutants fail a test.
- Not changed: earlier commits on the PR still carry a submitter's name in one commit message;
  only a force-push removes that, which Filip has not asked for.

### Two constructed recipes misread (2026-12-02)

- A later review found two opposite errors, confirmed against the Engine: two nested model calls
  in a call's input counted as one (the input was read with the prompt rule, so the Client's own
  `?q=(...)` form and two calls in one input were missed), and one model plus a file reference
  (`/blob/sha256/<hex>`) counted as two calls. Both came from constructed recipes; the seven
  recorded prod examples and all 668 public runs read as before.
- Fixed: a call's input is parsed as a source list and every call in it counts; `blob` routes
  are file references, not calls, in both the relative and the `url4://` form. Both recipes are
  tests; reverting either fix fails them (mutation-checked).

### Three decision and retry cases (2026-12-02)

- A later review reproduced three cases locally (SQLite, fake HubSpot): (1) an unreadable run at
  0.0 read as missing (`best or -inf`), so a fusion that only tied it was flagged; (2) with no
  readable solo, the verdict was a final False, so when the only possible solo later read, the
  fusion that beat it never got its flag; (3) `_recheck` reopened a row based on the status it
  had read earlier, so a row another run marked sent in between got True without its flag.
- Fixed: `_board_verdict` compares scores explicitly and waits while an unreadable run could
  block a win or provide the missing solo; `_record_verdict` stores the verdict with
  conditional updates against the row's current status. Each case is a test; each fix is
  mutation-checked.

### Waiting verdicts decided against a snapshot (2026-12-02)

- A later review reproduced a retroactive flag: a fusion at 0.8 whose only rival (0.9) could
  not be read did not qualify either way, yet the verdict waited; a solo at 0.5 submitted later,
  then the rival read as a fusion, awarded the old entry the flag. The mirror case: a stronger
  solo submitted later took back a win the fusion had when queued.
- Fixed for both: a waiting verdict stores a snapshot (`HubSpotSyncRecord.sota_snapshot`,
  migration 0027, nullable JSON) of the fusion's score, the best readable solo and each
  unreadable run with its score; `_recheck` decides against it, re-reading only those runs.
  With no readable solo, the verdict waits only if an unreadable run scored lower. A blocker
  deleted before it could be read closes the verdict as False. Tests for each case, each rule
  mutation-checked.

### Review of 799ddc7e0 (2026-12-02): one blocking, fixed

- Blocking: a stored url4 such as `https://[abc/x` parsed fine but made `urlsplit` raise inside
  the count, outside the parser's guard, so every sync run (dry or real) crashed at that score.
  Fixed: the whole read of a url4 is guarded and fails closed.
- Also fixed: the adapter no longer catches our own bugs (`ValueError`/`KeyError`/`TypeError`
  anywhere); it checks HubSpot's response shapes explicitly (`_body`, `_results`, `_key`,
  `_day`, `_history`) and turns only httpx errors into `CrmError`. `card_changes` and
  `kept_manual_values` now share one pass. A run whose own url4 cannot be read is decided False
  when it could not win even as a fusion. The re-check caches each re-read run's shape. A
  waiting row without a snapshot is logged as a warning. The board log line matches the rule.
  `main` merged; `uv.lock` regenerated with the current uv (revision 5, only `url4` added).
- Tests for each; a backoff test now checks something that could fail; prefix check replaced by
  a whole-list comparison.

### Finish the pending overlap fix (2026-12-02)

- Intent: finish the local failure-accounting change in #2074. When another sync run has
  already handled or changed every selected row, this run must not claim to have scheduled
  a retry, emit a failure line, or count that person as failed.
- Plan: keep the existing empty-selection guard, check the conditional database update's
  affected-row count, and apply the same accounting rule to the ambiguous-card refusal.
  Preserve the pending comment cleanup and the already approved test behavior.
- Validation: add deterministic overlap regressions with a local database and fake HubSpot;
  cover takeover before the read and before the update, changed verdicts, a remaining eligible
  row, and ordinary failure backoff. Trace callers with a worktree-local CodeGraph index,
  review the change in two passes, and run unskipped Scoreboard and repository gates.
- Outcome: completed. Eleven new regression cases pass; nine fail when run against the
  published head's old failure handling, while the two ordinary/partial-overlap controls pass.
  The related HubSpot suites passed (152 tests). Unskipped Scoreboard gates (including the
  full Python suite, coverage, types, lint and portal tests) and repository gates are green.
- Reviewed in two passes: CodeGraph caller/data-path tracing, then the update interleavings
  and tests against the published implementation. No public API or schema changes.
- Preserved the inherited comment-only cleanup; verified the existing test file has the same
  Python AST as its previously approved version, then refreshed its exact blob pin.
- Main's newly merged #2060 was brought into the branch without conflicts before the final
  Scoreboard gates. No live HubSpot or production writes were performed.

### Persist retry evidence and isolate ambiguous timestamps (2026-12-02)

- Review findings: a waiting SOTA snapshot forgets rivals classified during an earlier retry;
  a timezone-free HubSpot history timestamp can raise TypeError against a UTC timestamp and
  stop the entire batch.
- Plan: fold learned solo/fusion classifications into the existing snapshot, including the
  candidate's own shape, and refresh each row under a database lock so overlapping retries
  cannot overwrite progress. Reject timezone-free timestamps as CrmBadResponse for that
  contact. No schema or public API changes.
- Tests: reproduce a three-run decision with an intervening deletion; retain learned solo
  evidence too; exercise mixed timestamp histories through the real adapter and a two-contact
  sync. Run related regressions, CodeGraph caller/data-path review, and full repository gates.
- Outcome: both findings reproduced before the fix (seven failing cases, one valid-offset
  control passing). Added nine cases in two new files without editing prior tests. All 121
  related tests pass on SQLite; 77 database-focused tests pass on a temporary PostgreSQL
  server, including snapshot progress and dry-run rollback. The temporary server was stopped.
- Full Scoreboard and repository gates passed. Review pass one traced callers and data paths
  with CodeGraph; pass two checked historical evidence, deletion, transaction boundaries,
  backward-compatible snapshots, dry-run rollback, and per-contact error isolation against
  the actual diff and tests. No schema or public API changes; no live HubSpot writes.

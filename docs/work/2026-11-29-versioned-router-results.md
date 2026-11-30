---
ticket: OME-2063
stack: repo
status: done
started: 2026-11-29
finished: 2026-11-29
---

# Versioned Router results — stored-result contract amendment

## Intent

Today C15 adds the Router keys to `screamingface.candidate-result.v1` as optional fields. That
leaves a reader only two ways to decide when to apply strict checks: it can check every legacy
result strictly, or it can infer Router content from raw bytes. Replace that with one explicit
stored-result contract version carried in the result body:

- a Router-bearing result is `screamingface.candidate-result.v2` and is read strictly;
- every other result stays `screamingface.candidate-result.v1`, byte for byte, and never admits a
  Router key.

The SDK reader ships first. The Engine writer stays held, and activation stays a separate C12
decision.

## Planned changes

- `docs/spec/2026-11-16-router-recipe-extension/contracts.md`: amend C15 (stored results,
  persistence, `report.v1`) to the v1/v2 partition, the strict raw and semantic rules, the
  index receipt, the lane behavior, writer parity, the external boundary, the legacy audit, and
  rollout and rollback.
- `docs/spec/2026-11-16-router-recipe-extension/test-plan.md`: replace the C15 stored-result rows
  with the v1/v2 rows and the F1-F18 falsifiers.
- This ledger.

No other path changes: no overview, placement, product, fixture, dependency, lock or task mirror
edit.

## Test plan

- Docs only; no executable test changes. Verify the exact base, the three-path scope, Markdown
  tables, fences, links and anchors. Run the six repo gates.
- Cross-check every cited source range on the pinned base.

## Acceptance

- C15 states one version carrier, the selective v1/v2 partition, the strict raw (P1-P5) and
  semantic (S1-S4) rules, the receipt v1/v2 reuse rule, old-SDK poison recovery, and the
  copy/download/mixed/read-only behavior.
- C15 also states parked/held writer parity, the Studio v1-only boundary, additive `report.v1`,
  the legacy audit before activation, and readers-first rollout and rollback with no writer
  activation.
- The test plan carries F1-F18. The candidate is exactly three uncommitted paths.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
  - `docs/spec/2026-11-16-router-recipe-extension/contracts.md`: C15 snapshot bullet, a new
    stored-result contract bullet (the body's `schema` as the only authority with the index and
    receipt as derivatives, partition, P1-P5, S1-S4, index receipt, old SDK, lanes, trust
    boundary, Engine writer, external readers, rollout), the persistence sub-bullets and the
    `report.v1` note.
  - `docs/spec/2026-11-16-router-recipe-extension/test-plan.md`: one conditional prior-test
    transition and its notes (§2), two first failing tests (§3), the amended and new C15 rows, the
    F1-F18 falsifier table and the F13 cost protocol with its measured baseline (§5), two
    acceptance rows (§6) and the retained-cohort audit row (§7).
  - This ledger.
- **Commits:** none (uncommitted candidate).
- **Gates:** base `27b8d9b425f2df2b77e2ca0f0d2d230af41bc8a7`, equal to `origin/main` after a fresh
  fetch. Exactly the three paths above differ from the base. Tables, fences, relative links and
  anchors in the changed files are consistent. Every new file:line citation was re-read at the
  base. All six repository gates exit 0: `test_run_gates.py` (49 tests),
  `test_check_mirror_status.py` (50 tests), `test_pre_push.py` (8 passed),
  `test_fork_workflow_guards.py`, `check_loop_parity.py` and `check_mirror_status.py`, whose 135
  informational `no-ledger` lines predate this change and none of which concerns this ledger.
  The F13 cost protocol ran once at the base on CPython 3.12.9 and 3.13.11 with a prototype
  raw-rule pass: the generated bodies were identical on both versions and every cell passed, the
  tightest at 0.22.
- **Deviations:**
  - The new stored-result citations are at `27b8d9b42` and say so in place: the stored Router
    record readers they cite do not exist at the spec's file base `31c1158e8`.
  - The test plan names two leaves, `6, result reader` and `6, result writer`. Their design
    acceptance is "None", because the stored-result contract version is a wire decision, not a
    design rule.
  - The Engine `test_router_result_reader.py` transition is conditional: it stays unchanged if the
    Engine derives v2 from content on construction, and otherwise needs its own approval.
  - The F13 bounds (the 0.25 ratio, the 0.20 spread and the 4 MiB memory limits) are calibrated
    on the F13 baseline in the test plan. They become the reader leaf's gate once the protocol
    has produced them on the leaf.

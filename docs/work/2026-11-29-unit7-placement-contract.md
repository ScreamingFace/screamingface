---
ticket: OME-2062
stack: repo
status: done
started: 2026-11-29
finished: 2026-11-29
---

# unit7-placement-contract — pin Router placement reader and rollout semantics

## Intent

Apply the approved D7 Router placement contract amendment before any Unit 7 product reader or writer
lands. The amendment pins canonical block/JOIN identity, member and terminal reads, mixed-version
failure behavior, report/IR ownership, Cascade blank-answer escalation and the no-I/O capability
fence while preserving every unrelated Unit 6 and C19 contract.

## Planned changes

- `docs/spec/2026-11-16-router-recipe-extension/contracts-placement.md`: replace the residual C18
  placement section and old-reader paragraph with the approved final text.
- `docs/spec/2026-11-16-router-recipe-extension/test-plan.md`: replace only the approved Unit 7 rows,
  insert the ordered-effects fixture paragraph and update the mixed-worker rollout row.
- This ledger.

No overview, shared contracts, product, fixture, dependency, lock, task mirror or activation change.

## Test plan

- Verify every approved replacement/insertion anchor is unique on the exact base before applying it.
- Compare the resulting changed spec blocks byte-for-byte with the final approved packet, including
  the Cascade blank-answer wording and failed C5 code without an invented permanence claim.
- Validate Markdown structure, headings, fences, tables, relative links and named source anchors.
- Run publication-hygiene, `git diff --check` and full repo gates over the exact three-path candidate.

## Acceptance

- Exact two spec files plus this ledger and no other project path.
- Canonical block mapping, member/terminal identity, optional old-worker loss, C12 no-I/O fence,
  report/IR prerequisites, Cascade behavior and rollout/rollback text match the approved packet.
- All structure/link/spec-anchor/hygiene/repo checks are green; candidate remains uncommitted and
  unstaged.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** exactly the two planned spec files plus this ledger; no other project path.
- **Commits:** none; uncommitted candidate.
- **Gates:** a mechanical reconstruction from the exact final amendment packet matches both spec
  files byte-for-byte. Markdown headings and fences are balanced; both relative link targets and the
  one linked heading exist; approved anchors are unique; `git diff --check`, hygiene and full
  `run_gates.py repo` are green.
- **Deviations:** none. The five approved replacement/insertion blocks apply exactly to current main.

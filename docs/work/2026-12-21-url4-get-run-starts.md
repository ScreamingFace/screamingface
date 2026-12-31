---
ticket: OME-2220
stack: repo
status: in_progress
started: 2026-12-21
finished:
---

# url4-get-run-starts — spec: url4 recipes go through GET (Run-bound starts)

## Intent

The owner's rule of 2026-12-21: every url4 expression is sent through `GET /?q=`. Since E5 P2,
`POST /runs` carries each Candidate's url4 in its body. This unit writes the spec (and, after its
approval, the plan) that moves the url4 back to one GET for each Candidate, bound to the Run, and
keeps the Engine-driven fan-out and detach. It also writes the Case id list one time in the recipe,
so that a `cases=` run fits the URL limit (`OME-2214`). Docs only.

## Planned changes

- `docs/spec/2026-12-21-url4-get-run-starts.md` (new)
- `docs/plan/2026-12-21-url4-get-run-starts.md` (new)
- `docs/tasks/` mirror for this unit's leaf, at PR-open

## Design decisions (owner: Ionesio)

- A1 (2026-12-21): GET is mandatory for every url4 expression; a size check on a body is refused.
- A2 (2026-12-21): hard cut for Client v0.1.16 to v0.1.22.
- A3 (2026-12-21): the spec is approved, with Q1 to Q3 as proposed.
- The rest is the spec's §3. The plan's own decisions are P1 to P6 at its end.

## Test plan

- None: docs only. The spec's §6 lists the tests that the code PRs write first.

## Acceptance

- The owner approves the spec, then the plan.

## Evidence (2026-12-21, read-only)

- Recipe size: 21 URL bytes for each four-digit Case id, 24 for each five-digit id (three copies);
  MedXpert recipe 2,353 URL bytes; measured with the Engine code at 01201f50d.
- One-copy binding: on a url4 node, a named source `sel` referred to as `$sel` in the Cases
  step, the early-result intent and the aggregate intent gives the handlers the same text as today.
- `POST /runs` is the only request body that carries a url4 expression (Client requests and
  Engine POST/PUT routes read).
- Client v0.1.22 shows the Engine's `detail` for a 422 with a code it does not know.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the spec, the plan, this ledger and the task mirror
  `docs/tasks/2026-12-21-OME-2220-url4-get-run-starts.md`. No code.
- **Commits:** `9b3207275` `docs(spec): url4 recipes go through GET (Run-bound starts)`; then the
  records commit (task mirror, ticket numbers).
- **Gates:** none apply; the change is docs only. The pre-commit checks passed.
- **Deviations:** none. The owner approved the spec and the plan in session on 2026-12-21. The
  first code unit (the Case id list, plan unit S1) is built on `OME-2221`.

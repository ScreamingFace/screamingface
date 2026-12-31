---
id: OME-2220
linear_url: https://linear.app/openmined/issue/OME-2220/specify-that-url4-recipes-go-through-get-run-bound-starts
status: In Progress
type: task
priority: high
labels: [screamingface-engine, autonomous, agentic]
parent: OME-1294
created: 2026-12-21
closed:
---

# Specify that url4 recipes go through GET (Run-bound starts)

Write the spec and the plan for one rule: each url4 recipe goes to the Engine through
`GET /?q=`. A url4 recipe in a request body is not permitted.

Since the E5 P2 detached Run, `POST /runs` carries each Candidate's url4 in its JSON body. The
spec changes that: `POST /runs` carries names only, and each Candidate starts with
`GET /?q=<url4>`, bound to the Run by the headers `X-SF-Run` and `X-SF-Run-Candidate`. The
Engine refuses a url4 in a body (422 `url4_in_body`) with an upgrade message. The Case id list
is written one time in the recipe (the fix for `OME-2214`, built on `OME-2221`).

This ticket is the docs only. The code lands in three later PRs.

Spec: `docs/spec/2026-12-21-url4-get-run-starts.md`.
Plan: `docs/plan/2026-12-21-url4-get-run-starts.md`.
Ledger: `docs/work/2026-12-21-url4-get-run-starts.md`.
Branch: `OME-2220-url4-get-run-starts`.

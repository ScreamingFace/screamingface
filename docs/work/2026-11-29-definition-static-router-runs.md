---
ticket: OME-2064
stack: repo
status: done
started: 2026-11-29
finished: 2026-11-29
---

# definition-static-router-runs — make the C9 run definition set decidable

## Intent

Amend the Router Recipe contracts so the Engine can freeze every supported Router declaration before
execution without changing Router-free dynamic URL4. The contract defines definition-static Router
sites, conservative declaration counting, exact runtime membership, immutable lease lifetime and the
limited behavior of runtime-generated Router text.

## Planned changes

- `docs/spec/2026-11-16-router-recipe-extension/contracts-replay.md`
- `docs/spec/2026-11-16-router-recipe-extension/contracts.md`
- `docs/spec/2026-11-16-router-recipe-extension/contracts-entry.md`
- `docs/spec/2026-11-16-router-recipe-extension/test-plan.md`
- `docs/work/2026-11-29-definition-static-router-runs.md`

## Test plan

- Verify every replacement anchor is unique on the exact base before editing.
- Check Markdown structure and every relative link in the four specification files.
- Confirm normative text uses only the contract terminology.
- Confirm the diff contains exactly the five planned paths and no product, fixture, lock or workflow
  change.
- Run repository gates applicable to the docs-only candidate.

## Acceptance

- C9 defines static syntax, full carrier closure, duplicate/256 behavior, raw-definition identity,
  lease lifetime and membership-only dynamic Router enforcement.
- Router-free MedXpertQA and malformed-root capture lifecycle remain unchanged.
- C4, C13 and C14 precedence/error behavior is explicit and consistent.
- The test plan pins carrier, raw-dollar, malformed, MedXpertQA, manifest, lifetime and membership
  witnesses.
- URL4 and Engine implementation leaves have separate ledgers, exact eleven-path scope and #2089
  sequencing.
- Markdown/link/anchor/repository gates pass with an exact five-path diff.

## Implementation handoff

The contract is implemented in two package-owned leaves, eleven paths total.

### URL4 executable-carrier inspection

Merge first:

1. `packages/url4/src/url4/dag/execution_carriers.py` — new, at most 350 lines;
2. `packages/url4/src/url4/dag/__init__.py` — export only;
3. `packages/url4/tests/unit/test_execution_carriers.py` — new, at most 450 lines;
4. `docs/work/2026-11-29-url4-execution-carriers.md` — URL4 ledger.

The inspector reports static, dynamic, malformed and inert carriers according to runtime semantics.
It decides no Router policy and does not globally reject dynamic evaluator text.

### Engine declaration set, lease and membership

Starts after Router occurrence-model file admission, the C13 inline-entry route and the URL4 leaf:

1. `apps/screamingface-engine/src/screamingface_engine/router_run_scope.py` — new, at most 180 lines;
2. `apps/screamingface-engine/src/screamingface_engine/runner/router_definition_set.py` — new, at
   most 280 lines, consumes plain carrier records and imports no URL4;
3. `apps/screamingface-engine/src/screamingface_engine/runner/executor.py` — `_drive` composition,
   approximately 25 lines;
4. `apps/screamingface-engine/src/screamingface_engine/world/router_admit.py` — membership guard,
   approximately 20 lines, rebased after occurrence-model admission;
5. `apps/screamingface-engine/tests/unit/test_router_definition_set.py` — new, at most 450 lines;
6. `apps/screamingface-engine/tests/unit/test_router_definition_lifetime.py` — new, at most 350 lines;
7. `docs/work/2026-11-29-router-run-definition-set.md` — Engine ledger.

The Engine consumes URL4 through the editable workspace source, so the URL4 leaf must merge first but
no PyPI publication gates the Engine leaf. Required order: occurrence-model admission, C13 inline
entry, URL4 carrier inspection, Engine definition set, then draft PR #2089 rebases. #2089 preserves
the definition lease and `run_case_files()` in one `_drive` context and reruns both lifetime suites
on Python 3.12 and 3.13. The Engine leaf does not stack on #2089's non-main base.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the four planned Router Recipe specification files plus this ledger
- **Commits:** none (uncommitted candidate)
- **Gates:** `run_gates.py repo` — ALL GATES GREEN; docs structure, links, anchors and exact
  five-path checks green; `git diff --check` green
- **Deviations:** temporary application-only wording and a dropped contract sentence were removed;
  the final specification diff contains only the contract amendment

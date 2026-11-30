---
ticket: OME-2060
stack: screamingface
status: done
started: 2026-11-29
finished: 2026-11-29
---

# sdk-classifier-catalog-reader — read the Engine classifier catalog privately

## Intent

Add the dormant private SDK reader for the Engine's C17 classifier catalog so later Router preflight
can consume one strict, fresh, dependency-free view without changing the public Client surface. The
reader mirrors the Engine's exact envelope, row, input-contract and limits rules, preserves usable-row
order, and fails closed on malformed documents while omitting unusable rows.

## Planned changes

- `packages/screamingface/src/screamingface/_engine/classifiers.py` (new): strict codec, immutable
  private row types, and fresh sync/async readers over the existing Client GET seam.
- `packages/screamingface/tests/test_classifier_catalog.py` (new): sync/async freshness, exact wire,
  kept/omitted rows, duplicate IDs, malformed documents, existing HTTP errors, immutability and
  dependency-free import.
- This ledger.

No public Client method/export/snapshot, caller wiring, dependency, lockfile, capability, cache,
Router type, preflight code or live path changes.

## Test plan

- RED first: importing the private module fails before implementation; then both real Client seams
  perform one fresh `GET /v1/classifiers` per call with no query or `X-Profile`.
- Keep valid text, choice and text+choice rows in source order. Enforce the Engine's exact maxima,
  choice `max_options <= max_labels`, exact limits key sets and nullable limits only for text.
- Omit non-object/open/missing/ill-typed rows, invalid input-contract order, invalid limits and every
  occurrence of any duplicate string ID counted across all object rows, including unusable copies.
- Refuse malformed UTF-8/JSON, repeated keys, non-standard or non-finite numbers, deep recursion and
  open/malformed envelopes as one permanent `engine_contract_error`.
- Preserve existing authentication, status/permanence, transport and closed-client errors. Prove
  immutable rows/limits and a clean isolated import without Pydantic, Tortoise or LiteLLM.
- Run focused tests on Python 3.12 and 3.13, then full SDK gates on both interpreters and repo gates.

## Acceptance

- Exact three-path candidate; each new file remains at most 450 physical lines and no prior test is
  changed.
- Codec behavior matches the Engine C17 projection, including strict whole-document decoding,
  order, duplicate counting and choice bounds.
- Sync and async readers are private, fresh, side-effect-free on import/construction and use the real
  `_http_get` seam without caching or caller integration.
- Focused and full Python 3.12/3.13 SDK gates plus repo gates are green; no stage, commit, push, PR,
  issue, deployment or hosted action occurs.

## UTF-8 correction

The byte boundary must match the Engine: decode response bytes as strict UTF-8 before JSON parsing.
Malformed UTF-8 and otherwise-valid UTF-16/UTF-32 catalog documents are contract errors, while valid
multibyte UTF-8 remains accepted. This correction does not change the policy for a valid JSON
`\ud800` escape or any row, public, caller, cache, error, dependency, lock or snapshot behavior.

RED adds malformed-surrogate bytes and UTF-16/UTF-32 documents through both real Client seams, plus a
valid multibyte control. GREEN is the smallest codec-only change inside the existing exception adapter.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** exactly the planned three paths. The product reader is 222 lines and its focused
  test file is 377 lines; no prior file changed.
- **Commits:** none; this is an uncommitted candidate.
- **Gates:** RED first failed collection because the private module did not exist. The UTF-8
  correction RED then proved all six malformed-surrogate/UTF-16/UTF-32 sync/async rows were accepted
  before the fix. Focused tests pass 78/78 on Python 3.12 and 3.13, including valid multibyte UTF-8;
  focused product coverage is 100% statements and branches. Full
  `run_gates.py screamingface` is green on Python 3.12 and 3.13, including the unskipped append-only,
  lint, format, type, full coverage, Node, notebook, build and distribution checks. Full
  `run_gates.py repo` is green.
- **Deviations:** the first full local gate run lacked the declared `notebook` extra and stopped at
  unresolved optional UI imports. Synchronizing the locked extra fixed the environment; no source,
  dependency or lockfile changed. A nested-list `input_contracts` boundary was added after review to
  ensure an unusable row is omitted rather than raising.

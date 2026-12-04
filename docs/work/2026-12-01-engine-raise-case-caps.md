---
ticket: OME-1970
stack: screamingface-engine
status: done
started: 2026-12-01
finished: 2026-12-02
---

# engine-raise-case-caps — a sealed Case may take 28,000,000 bytes, and the inline path keeps its own lower cap (OME-1970 PR 9 of 10)

## Intent

With Case files sent by **blob reference** (PR 7, a few hundred bytes per file in each call, the
gateway swapping the stored file back in), the importer's 8,000,000-byte Case cap no longer has to
fit the gateway's 12 MiB body cap. What every call must still fit is the smallest request limit of
any host OpenRouter can pick: Vertex's 30,000,000 bytes (probed 27 Nov 2026 through OpenRouter:
29,998,330 bytes passed, 30,040,330 refused). This unit raises `MAX_CASE_BYTES` to 28,000,000,
leaving 2,000,000 bytes for the synthesizer's request, which carries the Case plus the members'
answers (decision 9). The inline path keeps its own lower cap, `INLINE_CASE_LIMIT_BYTES`
(12,320,768, PR 7, decision 8), checked when a run with `blob_refs` off is admitted: the cap
follows the path (spec 2026-11-11 §5.6). No sealed Case changes, so no fingerprint, published
revision or Case Digest moves.

## Research: every place the cap lives

- **The Case cap itself:** `apps/screamingface-engine/src/screamingface_engine_inspect/picture_input.py`
  `MAX_CASE_BYTES` (8_000_000), read at seal time by `_sealed_within_limits`. One constant; no
  copy in the SDK (`packages/screamingface`), the scoreboard, the gateway or url4.
- **The inline cap (stays):** `apps/screamingface-engine/src/screamingface_engine/benchmarks/picture_admission.py`
  `INLINE_CASE_LIMIT_BYTES = GATEWAY_BODY_CAP_BYTES - INLINE_REQUEST_HEADROOM_BYTES`
  = 12,582,912 − 262,144 = 12,320,768, checked by `refuse_oversize_inline_cases` only for a node
  registered as inline. Untouched.
- **The gateway's reference-path cap:** `apps/aigateway/src/aigateway/core/blob_limits.py`
  `DEFAULT_RESOLVED_REQUEST_MAX_BYTES = 30_000_000` (Vertex's limit) and
  `MAX_BLOB_UPLOAD_BYTES = 15_000_000` per file. Untouched; the new test reads the first.
- **"The Runner's default policy":** no Runner-side default policy holds a Case cap. The only
  Runner default near it is the run blob store's `BlobPolicy` (`artifacts/blob_schema.py`
  `DEFAULT_BLOB_MAX_BYTES = 8_000_000`, mirrored by `config.py` `blob_max_bytes`), which governs
  url4 attachment blobs (`x.attachments_too_large`, url4 `MAX_ATTACHMENT_BYTES = 8_000_000`), not
  Case files: PR 7 uploads Case files straight to the gateway, never into that store. Raising it
  alone serves nothing while url4 caps a run's attachments at 8,000,000. Not changed: the
  owner dropped this item from PR 9 on 2026-12-02.
- **Other 8,000,000s that are not the Case cap** (unchanged): url4 `MAX_ATTACHMENT_BYTES`, the
  chat endpoint's `MAX_BODY_BYTES` / `MAX_CHAT_INPUT_BYTES`, the gateway's community-page and SDK
  cache `BATCH_BYTES`.
- **Text mirrors of the 8 MB Case cap** (left as they are, see Deviations):
  `prepare.py` `ENIGMAEVAL_HELD_OUT_OVER_CASE_CAP` comment and its AIDEV-NOTE ("when the Case cap
  is raised, drop the ids that then fit, re-seal ... bump the published revision");
  `local_tasks/enigmaeval/README.md` lines 40-44 and 87; the `zerobench` and `enigmaeval`
  catalogue descriptions in `benchmarks.py` ("this catalogue's 8 MB Case cap");
  `docs/benchmarks-fidelity/enigmaeval.md` D3 (a dated record); the older spec
  `docs/spec/2026-10-16-OME-1535-file-input-execution.md` line 425; and
  `.claude/agents/sf-code-review.md` line 626 (process tooling, owner territory).
- **Pre-existing tests that pin the old cap or the "Case fits the gateway body" rule:**
  `tests/unit/test_picture_case_limits_fit_the_gateway.py:62` (the rule itself), and
  `tests/unit/inspect/test_picture_cases.py:351-371` (two tests that build a Case from two
  pictures of `MAX_CASE_BYTES // 2`, now 14,000,000 each, over the 5,242,880-byte per-picture
  floor). All three fail at 28,000,000. `test_url4_attachment_cap_fits_the_gateway.py` imports
  `_gateway_body_cap` from the first, so that helper stays.
- **Pins that must not move:** `test_benchmark_fingerprints.py` and `test_published_revisions.py`,
  202 passed with the change.

## Planned changes

- `picture_input.py`: `MAX_CASE_BYTES = 28_000_000`, its WHY citing the 27 Nov Vertex probe and
  the 2,000,000-byte synthesizer headroom; the module docstring's stage 4 reads 28 MB.
- `docs/spec/2026-11-11-attachment-blob-refs.md` §5.6 and §6: a dated amendment with both caps.
- New `tests/unit/test_case_cap_fits_the_hosts_request_floor.py` (extra-less) and
  `tests/unit/inspect/test_picture_case_cap_raised.py` (inspect lane).
- The edits to the three pre-existing tests above (owner approved 2026-12-02), recorded in
  `.claude/test-change-approvals/OME-1970.json`, which now names this branch.

## Test plan

- The cap plus 2,000,000 equals Vertex's 30,000,000, and fits the gateway's resolved-request cap
  read from `core/blob_limits.py` with `ast`.
- The importer seals a seven-picture 20.4 MB Case (EnigmaEval PuzzledPint row 283's shape), and
  refuses six pictures at the per-picture floor (31,457,280 bytes) naming "the limit is
  28,000,000".
- The inline path's cap plus 256 KiB fits the gateway's body cap, which is below the Case cap
  (edit of `test_picture_case_limits_fit_the_gateway.py`, owner approved 2026-12-02).

## Acceptance

- Each new test red on PR 8's head value and green after; each hand mutation of the constant red.
- Fingerprint and published-revision pins unchanged.
- ruff, ruff format, pyright clean on the touched files.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned: `picture_input.py`, the spec amendment, the two new test files,
  the three approved edits in `test_picture_cases.py` and
  `test_picture_case_limits_fit_the_gateway.py`, and the approval manifest.
- **Commits:** `ddf8a9dcf` (the cap, tests, ledger), then main merged in after PR 8 (#2137) landed.
- **Gates:** new tests 4 passed; red with `MAX_CASE_BYTES` at 8_000_000 (PR 8's value): 3 of 4
  (the resolved-cap test is a guard, green at 8,000,000 by construction). Hand mutants 28_000_001
  and 27_999_999: 3 and 2 red. On the branch after merging main: 391 of 392 passed in the 14
  relevant files (every test file naming the Case cap, the inline cap or the importer's picture
  capture, plus the fingerprint and published-revision pins). The one failure,
  `test_flag_off_sends_the_request_upstream_main_sends`, is the local inspect venv's `zstandard`
  adding `zstd` to httpx's `accept-encoding`; it compares against a recording from main and this
  PR does not touch it. The approval checker accepts both edited test files. ruff, ruff format
  and pyright (no extras) clean on the touched files.
- **Deviations:** the EnigmaEval held-out list, its comments and README, and the two catalogue
  descriptions keep their 8 MB wording: changing which puzzles are served is a new revision
  (the AIDEV-NOTE's procedure), not this PR, and the descriptions describe the published
  revision. Of the three held-out puzzles only `…20fa8` (seven pictures, each under the floor)
  fits now; `…20eb8` and `…20eb0` carry one picture each over the 5 MiB per-picture floor.
- **Added after review (owner, 2026-12-02):** the Engine chart's `config.aigatewayBlobRefs`
  default flips to `true`, so references ship with the code through Kargo and no environment's
  values file has to turn them on. New `tests/unit/test_chart_sends_case_files_by_reference.py`:
  red with the old `false`, green now; 77 passed with the chart-contract and connector tests.
- **Added after the second review (owner, 2026-12-03):** a reference run that turns inline (no
  upload route) refuses each call whose files are over the inline cap by name, before it is sent
  (`picture_admission.refuse_oversize_inline_call`, called from the transport); two new tests in
  `test_connector_case_file_refs.py`, the first red with the transport hook removed. The chart
  test now renders the chart (default, the cloud overlay, an explicit `false`) instead of reading
  its text. The Bedrock and Vertex probe numbers go into the cap's WHY and the spec. Stale texts
  fixed: `job_env.py` (chart default `true`), the EnigmaEval held-out comment in `prepare.py`
  (8,000,000 is now named as the limit of the time; the list itself is unchanged), and the
  lab_bench_2 README (28,000,000-byte Case limit). The ticket closes with PR 10 (#2222), so the
  mirror is back to `in_progress` and this PR refers to OME-1970 rather than closing it.

---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-02
finished: 2026-12-02
---

# importer-pdf-parts — the importer seals a PDF part as a file part (OME-1875, PR 1)

## Intent

GDP.pdf (OME-1875) is the first Benchmark that sends a PDF to the Candidate. The run path has
carried PDFs since OME-1803 (`candidate_input.py` `FilePart`), but the importer's Case capture
(`picture_input.py`) refuses any part that is not text or a picture, so no Benchmark can seal
one. This unit teaches capture to seal inspect's `ContentDocument` as a v2 `file` part, typed
by its `%PDF-` signature, and to refuse a PDF over the hosts' per-PDF floor,
`MAX_PDF_BASE64_BYTES = 20_000_000` bytes of base64 (Bedrock through OpenRouter, probed 24 and
26 Nov: a 15.0 MB file passed, 15.01 MB refused), the constant OME-1970 left to this ticket.
No existing Benchmark's Cases change: a Case with no PDF takes exactly the code path it took.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/picture_input.py` — accept a
  `document` part in the user message; seal it as `{"type":"file","file":{"file_data":
  "data:application/pdf;base64,…","filename":…}}`; `MAX_PDF_BASE64_BYTES`; signature check.
- `apps/screamingface-engine/tests/unit/inspect/test_pdf_cases.py` — new.

## Test plan

- A PDF part is sealed as a file part, in inspect's order, with inspect's filename; read back
  by the shared parser; the Case Digest is stable across two captures.
- A PDF at the floor (20,000,000 bytes of base64) is sealed; one base64 step over is refused
  by name and the refusal never quotes the bytes.
- Bytes that are not a PDF (a PNG labelled application/pdf) are refused.
- A PDF in a system message, by URL, or outside the replay cache is refused.
- The Case cap still applies to a Case carrying a PDF.
- Existing pins: `test_picture_cases.py`, `test_picture_case_cap_raised.py`,
  `test_case_digest.py`, `test_benchmark_fingerprints.py`, `test_published_revisions.py`
  stay green untouched.

## Acceptance

- New tests red on `OME-1970-pr9-engine-raise-case-caps`, green on this branch.
- No pre-existing test edited; the fingerprint and published-revision pins pass unchanged.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus a one-line docstring fix in `capture.py` (`_input_text`
  said `picture_input.py` refuses documents; it no longer does).
- **Commits:** `54a8570f9 feat(screamingface-engine): seal a PDF part as a file part and check
  it against the per-PDF floor (OME-1875)`; `c3543f004` merges PR 9 of OME-1970 (#2212, tip
  `493200b1c`), the base this PR stacks on; then this ledger's close.
- **Gates (relevant files only, per the owner's rule), after the merge:** 429 passed across
  `test_pdf_cases.py` (new, 14), `test_picture_cases.py`, `test_picture_case_cap_raised.py`,
  `test_capture.py`, `test_case_digest.py`, `test_shrunk_pictures.py`,
  `test_local_task_lab_bench_2.py`, `test_local_task_enigmaeval.py`,
  `test_one_envelope_reader.py`, `test_picture_case_limits_fit_the_gateway.py`,
  `test_case_cap_fits_the_hosts_request_floor.py`, `test_benchmark_fingerprints.py`,
  `test_published_revisions.py`, `test_engine_ci_path_filters.py`; ruff check, ruff format and
  pyright clean on the 3 touched files. The new test reads no repo file outside
  `apps/screamingface-engine`, so the workflow's path filters are unchanged. New tests on the base `9826bac8e`: the file fails to import (`MAX_PDF_BASE64_BYTES`
  does not exist); with the constant inlined, 13 of 14 fail (the 14th only asserts the
  constant's value). Hand mutation sweep (no mutmut in this repo): 8 mutants on the new lines,
  8 killed.
- **Deviations:** none. Surge's Samples carry no target (criteria in metadata); capture needs a
  text target, so the local Task (PR 3) puts the criteria in `target` (owner decision, 2 Dec,
  OME-1875 Decisions 5-10, which also keep inspect's filename on each sealed PDF). All 100
  GDP.pdf files open with `%PDF-` at byte 0 (checked by range request on
  `sleepyheeler/GDP.pdf`), so the strict signature check refuses none of them.
- **Review round (4 Dec, owner-approved fixes):** a PDF now counts against the same 20 as a
  picture (Bedrock and Vertex count document blocks toward the 20-block threshold), which also
  bounds PDFs per Case; a document asking for citations is refused; a file name given with a
  path is sealed as its last segment; the floor is checked from the file's size before
  encoding; a conformance test ties `MAX_PDF_BASE64_BYTES` to the gateway's
  `MAX_BLOB_UPLOAD_BYTES`. Test changes inside this PR's own new file: the "PDF does not count"
  test is replaced by the 19 + 1 / 20 + 1 pair, and the test that only repeated the constant is
  dropped (owner's call). Gates: 81 passed across `test_pdf_cases.py` (18),
  `test_case_cap_fits_the_hosts_request_floor.py`, `test_picture_cases.py`,
  `test_picture_case_cap_raised.py`, `test_picture_case_limits_fit_the_gateway.py`,
  `test_engine_ci_path_filters.py`; ruff and pyright clean on the 3 touched files. The 4 new
  behaviour tests fail against the previous importer source.
- **Owner verify:** one Bedrock probe through OpenRouter with two PDFs of about 10.2 MB of
  base64 each in one request, to tell whether the 20,000,000 floor is per PDF or per request;
  the probe values quoted here (15.0 / 15.01 MB) and in the gateway's `blob_limits.py`
  (14.8 / 15.3 MB) disagree and are corrected once it has run.

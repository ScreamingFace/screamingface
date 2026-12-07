# Spec — short inline video as a model input (url4, Engine, Gateway) (OME-2143)

Parent epic: `OME-1330` (vision / multimodal benchmark support); follows `OME-1529`
(image inputs in url4, Done).
Landings: `aigateway`, `url4-sdk`, `screamingface-engine`, `client-sf` — one sub-issue each.
Evidence: `docs/work/2026-12-07-video-input-gateway-probe.md`. Code read at `origin/main` `26c2ff41f`.

## 1. Why

A grantee asked for video benchmarks (NExT-QA, Video-MME, LVBench). Today a video cannot
enter a run at all: url4 and the Engine accept images and PDF only.

The probe on 2026-12-07 showed the provider side already works. An inline `video_url` part
(MP4, WebM, MOV) sent through the Gateway to two OpenRouter models was answered correctly in
16 of 16 calls. What is missing is everything that decides whether a video may be sent, and
everything above the Gateway that would send it.

## 2. Goals

- G1. A url4 source with `;accept=video/mp4`, `video/webm` or `video/quicktime` becomes a run
  attachment, exactly as an image does today.
- G2. The Engine sends it to the Gateway as a `video_url` content part, by blob reference.
- G3. `/v1/models` says which models take video, and a model that does not is refused before
  any paid call.
- G4. The Engine's OpenAI-compatible chat endpoint accepts an inline `video_url` part.
- G5. A paid e2e matrix proves the full path on OpenRouter for the three containers.

## 3. Non-goals

- Long video. The per-run cap stays 8,000,000 bytes (about 64 s at 1 Mbps, about 213 s at
  300 kbps). Frame sampling, transcoding and provider file uploads are a separate spec.
- Benchmark Cases that carry video, and importing NExT-QA or any lmms-eval task. They depend
  on the long-video decision (section 8, Q1 and Q2).
- Audio input, and the audio track of a video as a separate modality.
- A video token class in usage. Video tokens stay inside `prompt_tokens`.
- Remote video URLs passed to a provider. Bytes are fetched once by url4 and travel inline.
- An SDK "attach a file" API (`OME-1547` stays as it is).
- Folding the three copies of the byte-signature table into one package.

## 4. Anti-goals: this fails even if it works when

- A video sent to a model without the video modality is answered from the prompt text alone.
- A `file` part carries a video. The probe showed OpenRouter answers 400 or "I can't view the
  video" for that shape. `file` stays PDF only.
- A model is listed with `video` on anything but evidence: an unknown model is text only.
- A container we did not sniff reaches a provider under a video MIME type.
- An image or PDF request behaves differently after this change.

## 5. Design

### 5.1 Types

| MIME type | Container | Signature |
|---|---|---|
| `video/mp4` | ISO-BMFF | `ftyp` at offset 4, major brand not `qt  ` |
| `video/quicktime` | ISO-BMFF | `ftyp` at offset 4, major brand `qt  ` |
| `video/webm` | EBML | `1A 45 DF A3`, and DocType `webm` in the EBML header |

`video/mov` is not accepted as a declared type; `.mov` is `video/quicktime`. The declared type
must match the sniffed one, as for images. Codecs are not inspected: a container the provider
cannot decode comes back as the provider's refusal, mapped to the typed 422 that exists today.

### 5.2 The content part (wire format)

Inline: `{"type": "video_url", "video_url": {"url": "data:video/mp4;base64,…"}}`

By reference, Engine to Gateway (same closed shape rules as `image_url`):
`{"type": "video_url", "video_url": {"url": "blob:sha256/<hex>"}, "x_media_type": "video/mp4", "x_size": 7968}`

`video_url` has no `detail` key. An `http(s)` URL stays refused with reason `remote_url`
(already true; the probe confirmed 422).

### 5.3 Capability vocabulary (Gateway)

`InputModality` becomes `Literal["text", "image", "pdf", "video"]`, canonical order as written.

| Provider | Source | Mapping added |
|---|---|---|
| OpenRouter | live catalogue `architecture.input_modalities` | `video` → `video` (today dropped) |
| HuggingFace | router catalogue | `video` → `video` (today dropped) |
| Gemini, Antigravity | declared family table | `video` only after one live call per family answers the known-answer clip |
| Anthropic, OpenAI, Codex, Ollama, remote endpoint | declared | unchanged: no `video` |

`audio` stays dropped. Dynamically admitted OpenRouter models must carry `video` too: the probe
admitted two video models and both were listed as `["text", "image"]`.

### 5.4 Gateway request path

- `core/content_parts.py`: `MediaPart.kind` gains `"video"`; `_parse_item` understands
  `video_url`; `_PART_MODALITY` gains `"video_url": "video"`; the reference tables gain the
  `video_url` row; `x_media_type` may be one of the three types in 5.1.
- `core/media_intake.py`: a `video_url` part must be a `data:` URI or a blob reference, the
  same rule `image_url` has. Today it is only scanned for a remote URL.
- `check_input_modalities` then refuses a `video_url` for a model without `video`:
  422 `unsupported_content_part`, reason `modality_unsupported video`.
- Plugins that parse parts: Gemini and Antigravity map a video `MediaPart` to
  `inlineData {mimeType, data}` (the adapter is already type-neutral). Codex, Ollama and the
  remote endpoint refuse it with the typed 422. Pass-through providers (OpenRouter, Anthropic,
  OpenAI, HuggingFace) are unchanged; the backstop above is what protects them.
- `core/blob_upload.py`: the signature table gains 5.1. Caps are unchanged
  (`MAX_BLOB_UPLOAD_BYTES` 15,000,000; body 12 MiB; resolved request 30,000,000).
- Memory: the factors in `core/blob_limits.py` were measured with pictures and PDFs. The path
  is base64 and type-blind, so the same factors are expected. This is measured, not assumed:
  see acceptance A6.
- Request cache and frozen copies key on canonical JSON and need no change; one test pins that
  an inline and a referenced video request share a key.

### 5.5 url4

- `ATTACHMENT_TYPES` (`dag/attachment_sources.py`) gains the three types. Everything else in
  the attachment side-channel is already type-blind (`RunFiles`, sha256 check, live byte budget).
- `Attachment.detail` is ignored for video.
- `MAX_ATTACHMENTS` (20) and `MAX_ATTACHMENT_BYTES` (8,000,000) are unchanged.
- `TokenUsage` is unchanged. The wire stays closed; no `video_tokens` key.
- Blob-reference grammar (`blob:sha256/<hex>`) is unchanged.

### 5.6 Engine

- `artifacts/blob_schema.py`: `ATTACHMENT_MEDIA_TYPES` and `MEDIA_TYPE_SIGNATURES` gain 5.1;
  `config.py` `blob_media_types` default follows.
- `world/attachment_parts.py`: a `data:video/…` attachment becomes a `video_url` part (today
  every non-image becomes `file`); `_EXTENSIONS` gains `mp4`, `webm`, `mov`.
- `benchmarks/picture_admission.py`: `PART_MODALITIES` gains `"video_url": "video"` and
  `attachment_modality` maps `video/*` of 5.1 to `video`, so a blind model refuses the run with
  `intent_error` before any paid call.
- `world/case_file_refs.py`: `video_url` parts are uploaded once per run and rewritten to
  references, like `image_url` and `file`.
- Chat endpoint: `UserPart` gains `VideoPart` (`chat/wire.py`), `data:` only
  (`rest/chat_body.py`). Audio stays refused.

### 5.7 Errors

| Case | Answer |
|---|---|
| Model lacks `video` | 422 `unsupported_content_part`, `modality_unsupported video`; Engine: `intent_error` before dispatch |
| Remote URL in `video_url` | 422 `unsupported_content_part`, `remote_url` (today) |
| Declared type and bytes disagree, or unknown container | 422, same code as an image mismatch |
| Video in a `file` or `image_url` part | 422 (today) |
| Over the body cap | 413 `request_too_large` (today) |
| Over the url4 run budget | url4's existing attachment-budget error |
| Provider cannot decode | provider 415 or 400 mapped by `provider_media_refusal` |

### 5.8 Usage

No new field. `image_and_file_tokens` keeps its meaning and does not count video. The probe
showed OpenRouter reports the video inside `prompt_tokens` (532 and 667 for the 3 s clip).

### 5.9 E2E

A workbench notebook `video_input_matrix` next to `image_input_matrix`
(`packages/screamingface/tests/e2e/workbench/`), `local` target only, paid, budget 0.50 USD.

- Fixtures: `token.mp4`, `token.webm`, `token.mov`, each under 100 kB, generated by a checked-in
  script. The clip shows four digits one after another, so one frame cannot answer; the
  expected answer is the full number.
- Models: `openrouter/qwen/qwen3.7-flash`, `openrouter/z-ai/glm-5.3-flash` (both answered the
  probe), plus one model without video to prove the refusal.
- Path: url4 attachment → Engine → Gateway → OpenRouter, every hop checked by trace id.

## 6. Decided

- D1. Part shape is `video_url`, not `file`. Reason: probe, 16 of 16 against 0 of 16.
- D2. Inline only, caps unchanged. Owner, 2026-12-07.
- D3. MP4, WebM, MOV. Owner, 2026-12-07.
- D4. No url4 usage-wire change. Reason: it keeps the url4 change to one allow-list and three
  rows, and no provider on the pass-through path reports video tokens separately.
- D5. `video` is published only on evidence; declared families need a live known-answer call.
- D6. Signature tables stay three copies in this epic; each gains the same rows and the same
  tests.

## 7. Delivery

Eight PRs, each its own sub-issue under the epic. No two edit the same file.

| # | Landing | Change | After |
|---|---|---|---|
| 1 | `aigateway` | `video` in the vocabulary; OpenRouter, HuggingFace and admission mapping | — |
| 2 | `aigateway` | `video_url` parsing, intake rule, modality backstop, per-plugin refusal, Gemini `inlineData` | 1 |
| 3 | `aigateway` | upload signatures, `video_url` reference shape, cache-key test, memory measurement | 2 |
| 4 | `url4-sdk` | `ATTACHMENT_TYPES`, conformance tests | — |
| 5 | `screamingface-engine` | blob store types and signatures, part builder, admission | 2, 4 |
| 6 | `screamingface-engine` | reference rewriting for `video_url`; chat endpoint `VideoPart` | 3, 5 |
| 7 | `client-sf` | `video_input_matrix` notebook and fixtures | 6 |
| 8 | `url4-sdk` | `public-docs` files page: video types, limits | 4 |

## 8. Open questions for the owner

- Q1. Long video (Video-MME 17 min, LVBench 68 min average): frame sampling in the importer,
  or provider file uploads? Not answered here; it decides whether those benchmarks are feasible.
- Q2. Should Benchmark Cases carry video in this epic (NExT-QA, 44 s average, may fit after
  downscaling) or in the next one?

## 9. Acceptance

- A1. `GET /v1/models` lists `video` for `openrouter/qwen/qwen3.7-flash`, including after
  dynamic admission, and never for a model with no evidence.
- A2. The same `video_url` request answers 200 for a video model and 422
  `modality_unsupported video` for a text-and-image model, with no provider call in the second
  case (asserted on the outbound transport).
- A3. Each of the three containers passes sniffing under its own type and fails under another;
  AVI and WAV (both `RIFF`) and Matroska without DocType `webm` are refused.
- A4. A url4 expression with `;accept=video/mp4` yields one attachment and one `video_url` part
  on the last user message; with `;accept=video/x-msvideo` it stays a text source, as today.
- A5. Engine to Gateway traffic for a video run contains a reference, not inline bytes, and the
  upload happens once per run.
- A6. An 8,000,000-byte video request through the Gateway stays inside the dispatch budget, and
  the measured peak memory per byte is at or under `DISPATCH_MEMORY_FACTOR`. If it is over, PR 3
  stops and reports.
- A7. Every existing image and PDF test passes unchanged.
- A8. `video_input_matrix` is green on `local` for both models and all three containers, shows
  the refusal row, and stays under its budget.

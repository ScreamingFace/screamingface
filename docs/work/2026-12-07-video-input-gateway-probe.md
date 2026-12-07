---
ticket: OME-2143
stack: repo
status: done   # planned | in_progress | done | blocked
started: 2026-12-07
finished: 2026-12-07
---

# video-input-gateway-probe — does inline video reach an OpenRouter model through the Gateway?

## Intent

A grantee asked for video benchmarks (NExT-QA, Video-MME, LVBench). Before a spec for video
input is written, measure two unknowns with no product code change: whether OpenRouter
accepts inline `data:` video, and whether the Gateway (LiteLLM 1.102.1) forwards it.
Follows the image-input epic OME-1529.

## Planned changes

- None under `apps/` or `packages/`. This ledger only. Probe scripts and fixtures live outside the repo.

## Test plan

- Fixtures: a 3 s, 640 px clip of the repo's `fixtures/image_input/token.png` (shows `7392`)
  as MP4 (H.264), WebM (VP9) and MOV, 8–13 kB each.
- Control: the clips straight to `openrouter.ai/api/v1/chat/completions`.
- Gateway: the same bytes through an in-process Gateway (`create_app()` under `TestClient`,
  the way `apps/aigateway/tests/live/test_openrouter_live.py` boots it), the key stored as a
  normal encrypted Connection.
- Matrix: 3 containers (MOV under both `video/quicktime` and `video/mov`) × 2 part shapes
  (`video_url`, `file`) × models. Negatives: remote `https://` URL, body over 12 MiB.

## Acceptance

- Every cell has a recorded status. Spend stated. Worktree holds only this file.

## Outcome (fill at the end — required before COMMIT)

Read at `origin/main` 26c2ff41f. Models: `qwen/qwen3.7-flash`, `z-ai/glm-5.3-flash`
(`google/gemma-4-26b-a4b-it:free` returned 429 "rate-limited upstream" on all 8 control
calls and was dropped).

| Path | Part shape | MP4 | WebM | MOV (`video/quicktime`) | MOV (`video/mov`) |
|---|---|---|---|---|---|
| Direct to OpenRouter, qwen | `video_url` | 200, `7392` | 200, `7392` | 200, `7392` | 200, `7392` |
| Direct to OpenRouter, glm | `video_url` | 200, `7392` | 200, `7392` | 200, `7392` | 200, `7392` |
| Gateway, qwen | `video_url` | 200, `7392` | 200, `7392` | 200, `7392` | 200, `7392` |
| Gateway, glm | `video_url` | 200, `7392` | 200, `7392` | 200, `7392` | 200, `7392` |
| Direct to OpenRouter, qwen | `file` | 400 | 400 | 400 | 400 |
| Direct to OpenRouter, glm | `file` | 200, "can't view the video" | same | same | same |
| Gateway, both models | `file` | 422 `unsupported_content_part` (`modality_unsupported pdf`) | same | same | same |

- Negatives through the Gateway: remote `https://` `video_url` → 422 `remote_url`;
  13 MiB body → 413 `request_too_large` (limit 12,582,912 bytes).
- `/v1/models` lists both models as `["text", "image"]`: the video capability is dropped
  (`plugins/openrouter_provider/live_models.py:126-127`).
- Usage: `prompt_tokens` 532 (qwen) and 667 (glm) through the Gateway, so the video is
  counted as input tokens; no video-specific usage field.
- Spend: 0.002004 USD over 42 calls, plus one key-validation call not totalled.

**Findings**

1. Inline `video_url` works today from the Gateway down: 16 of 16 answers correct.
2. The `file` part shape does not carry video, on OpenRouter or in the Gateway.
3. Nothing above the Gateway can send video yet: url4 `ATTACHMENT_TYPES`
   (`packages/url4/src/url4/dag/attachment_sources.py:32`), the Engine `UserPart` union
   (`chat/wire.py:112`) and the Engine part builder allow image and PDF only.
4. Size is the open design question: 8 MB per run (`_caps.py:54`) is about 64 s at 1 Mbps or
   about 213 s at 300 kbps; the requested benchmarks average 44 s to 68 min per video.

- **Actual files:** this ledger, `docs/spec/2026-12-07-video-input.md`, `docs/tasks/OME-2143-video-input-spec.md`.
- **Commits:** see PR (squash-merged).
- **Gates:** not applicable (no code change).
- **Deviations:** (1) the Gateway ran in-process, not through `screamingface up` on :9105,
  so the Engine and SDK hops were not exercised; (2) the Gateway's key check uses a free
  model that was rate-limited (503 `api_key_validation_unavailable`), so
  `AIGW_OPENROUTER_VALIDATION_MODEL` was set to `openrouter/qwen/qwen3.7-flash` for the run;
  (3) local ffmpeg has no `drawtext`, so the clips are a still image held for 3 s, which
  does not test motion understanding.

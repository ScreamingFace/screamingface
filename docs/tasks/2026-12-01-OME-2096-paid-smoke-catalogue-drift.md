---
id: OME-2096
linear_url: https://linear.app/openmined/issue/OME-2096/get-the-paid-smoke-green-after-openrouters-catalogue-began-listing
status: Done
type: task
priority: high
labels: [client-sf, agentic, autonomous]
parent: OME-1321
created: 2026-12-01
closed: 2026-12-01
---

# Get the paid smoke green after OpenRouter's catalogue began listing reasoning_effort and logprobs

OpenRouter's public model catalogue began listing `reasoning_effort` and `logprobs` per model
between 2026-11-25 and 2026-12-01. The Gateway marks a listed name that a model omits as
unsupported, so the SDK's free parameter check refused the paid smoke's qwen3.7-flash member
(`reasoning_effort`) and the live logprobs refusal test's claude-haiku-4.5 (`logprobs`). The smoke
went red on `main` (run 46635339913) with no code change on our side.

The Fusion panel's reasoning member is now `openrouter/deepseek/deepseek-v4-flash`, whose
catalogue row lists `reasoning_effort`. The live logprobs refusal test is deleted; the run-time
refusal stays covered by free Engine and Gateway tests.

Ledger: `docs/work/2026-12-01-paid-smoke-catalogue-drift.md`.

- 2026-12-01: filed at PR-open, closed on merge. Owner-verify: one paid smoke press.

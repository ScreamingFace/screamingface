---
id: OME-1970
linear_url: https://linear.app/openmined/issue/OME-1970/check-every-case-against-the-hosts-size-floor-when-it-is-sealed-and
status: done
type: feature
priority: high
labels: [screamingface-engine, agentic, design-session]
parent: OME-1330
created: 2026-11-19
closed: 2026-12-03
---

# Check every Case against the hosts' size floor when it is sealed, and send Case files by blob reference

OpenRouter picks the host for every model call, and the smallest host (Amazon Bedrock) refuses
pictures and requests that our 8 MB Case limit lets through. So a sealed Case could pass or fail
depending on the host. The team decided on 24–25 Nov: every Case fits the measured floor of
every host, checked once at seal time (5,242,880 bytes of base64 per picture, 8000 px a side,
about 20 MB of base64 per PDF, 30,000,000 bytes per Case), and Case files travel to the gateway
by blob reference so a Fusion's memory stops multiplying with its member count. Planned as a
stack of 10 PRs.

- 2026-11-26: PR 1 fits HLE's one picture over 8000 px (Case 250, HLE Diamond Case 35), which
  failed on every Claude Candidate and on GPT-6 Astra Pro and GPT-6.1 Terra Pro in the 6 Nov
  runs. PR 2 adds the per-picture check at seal (bytes, side, GPT's 32 px patch count) and re-sends
  `labbench2_figqa2_img` Cases 4 and 82 as lossless WebP (published id held by named exception: same pixels, only the file format changed).
  PRs 3 and 4 build the gateway's cache key for a reference request and its upload route and
  file store.
- 2026-12-02: PRs 5–9: the gateway accepts reference parts (PR 5) and admits resolved calls under
  one memory total shared by the file store, uploads and calls (PR 6); the Engine uploads each
  Case file once per run behind a flag (PR 7) and uploads again on `x.blob_unknown` (PR 8); the
  sealed Case cap rises to 28,000,000 bytes while inline runs keep their own 12,320,768-byte cap
  (PR 9). PR 9 also turns the Engine chart's `aigatewayBlobRefs` on by default, so every
  environment deployed from the chart sends Case files by reference; a run whose gateway has no
  upload route turns inline and refuses a call over the inline cap by name. Owner-verify: one
  concurrent reference run on dev before promotion. PR 10 closes the ticket. `OME-1978` and
  `OME-1875` follow.
- 2026-12-03: PR 10 turns references on in the Engine's own world config, so a local run with no
  setting sends references like a pod; `blob_refs = false` or `AIGATEWAY_BLOB_REFS=false` still
  sends inline, and an empty env value is a config error. A replay now sends its Case files by
  reference too, so a Case over the inline cap can be replayed. Closes the ticket.
  Owner-verify: one concurrent reference run on dev before promotion.

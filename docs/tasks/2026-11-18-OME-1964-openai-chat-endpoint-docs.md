---
id: OME-1964
linear_url: https://linear.app/openmined/issue/OME-1964/document-the-openai-compatible-chat-endpoint-in-the-public-docs
status: done
type: feature
priority: medium
labels: [client-sf, agentic, autonomous]
parent: OME-1297
created: 2026-11-18
closed: 2026-12-03
---

# Document the OpenAI-compatible chat endpoint in the public docs

The public docs get the guide page `/sf-client/guides/openai-api`: the base URL, the two forms
of the `model` field, hosted access, examples for the OpenAI Python SDK, pi and opencode, the
answer shape, streaming, tools, the error codes, and each limit of the feature. Engine tests run
the Python examples and check that the page states each limit.

- Parent epic: `OME-1297`. It ships in the PR of `OME-1963`.
- Spec: `docs/spec/2026-11-17-engine-openai-chat-endpoint/prd/docs.md`
- Ledger: `docs/work/2026-11-17-engine-openai-chat-endpoint.md` (unit U7)
- Not checked: the pi and opencode examples against the clients (the page says so).
- **Changed on 2026-11-24 (owner order):** the Tools section of the page now says that tool calls
  are not available (400 `tools_not_available`). The six limits of a request with tools left the
  page; one new limit names the refusal.

## Close

- 2026-12-03: PR #1937 squash-merged as `8a9df90f9` on 2026-11-25. Linear Done 2026-12-03 with a close-comment that names the PR and the merge commit; checked against `origin/main`. Not filed: the SDK accessor for the Candidate URL4.

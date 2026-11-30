---
id: OME-2090
linear_url: https://linear.app/openmined/issue/OME-2090/idea-a-clearer-sfconnect-message-when-the-engine-url-starts-with-http
status: Done
type: improvement
priority: low
labels: [client-sf, improvement-ideas, agentic, autonomous]
parent:
created: 2026-11-30
closed: 2026-11-30
---

# Idea: a clearer sf.connect() message when the engine URL starts with http://

A user set `engine_url` to `http://` for a hosted SF Engine and ran `sf.connect()`. The
Connections panel showed only "SF Engine provider connection failed with HTTP 301". The hosted
hostnames redirect plain HTTP to HTTPS, and the SDK is correct not to follow the redirect, but
the message did not tell the user to set the `https://` address.

This unit does idea 2 of the ticket: a provider-connection error for a redirect from `http` to
`https` on the same host has a hint with the HTTPS address. Idea 1 (an HTTPS check on the panel
path) is not done.

The ticket has the `improvement-ideas` label, so it has no parent epic (owner decision,
2026-11-30). GitHub issue: #2166.

Spec: `docs/spec/2026-11-30-connect-http-redirect-hint.md`.
Plan: `docs/plan/2026-11-30-connect-http-redirect-hint.md`.
Ledger: `docs/work/2026-11-30-connect-http-redirect-hint.md`.
Branch: `OME-2090-connect-http-redirect-hint`.

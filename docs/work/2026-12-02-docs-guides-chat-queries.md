---
ticket: OME-2105
stack: public-docs
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-02
finished:
---

# docs-guides-chat-queries — Group the SF Client How-to guides into Evaluations + Chat queries

## Intent

The SF Client "How-to guides" sidebar is a flat list. OME-1963 (#1937) shipped chat on
recipes (the `api/chat` reference) and the OpenAI-compatible route guide (`guides/openai-api`),
but there is no beginner how-to for querying a recipe via `recipe.chat`, and the eval-flow
guides read as a loose pile. This unit groups the guides under two new nav sections —
**Evaluations** and **Chat queries** — and adds the missing native-chat on-ramp guide,
**Query a fusion**, so a reader who composed a candidate can call it like a chat model without
first reading the dense reference.

## Planned changes

- `public-docs/src/navigation/sf-client.ts` — in `sfClientNavigation` → How-to guides:
  - new **Evaluations** group: Choose a benchmark, Run an evaluation, Manage experiments,
    Publish to the leaderboard, Reproduce & share.
  - new **Chat queries** group: Query a fusion (new), OpenAI-compatible Client.
  - rename the `guides/openai-api` label "Use an OpenAI client" → "OpenAI-compatible Client".
  - leave "Use the community's cache" and "Manage the Client" top-level (not listed by the user).
- `public-docs/src/pages/sf-client/guides/QueryAFusionPage.vue` — NEW guide, route
  `/sf-client/guides/query-a-fusion`; reuses existing `@/snippets/chat/*` files; links to the
  `api/chat` reference for the full spec.
- `public-docs/src/router/index.ts` — add the `query-a-fusion` route.
- `public-docs/src/pages/sf-client/guides/OpenAiApiPage.vue` — DocLayout `title` →
  "OpenAI-compatible Client" (file name + route unchanged; both are path-referenced by tests).
- `public-docs/src/pages/sf-client/api/ChatPage.vue` — update the cross-link label to the new
  name; fix the duplicated "value of `stream`:" fragment.
- `public-docs/CLAUDE.md` — add the `query-a-fusion` row to the Pages & routes table.

## Test plan

- `cd public-docs && npm run type-check && npm run lint && npm run build` — nav/route wiring compiles.
- `cd packages/screamingface && uv run pytest tests/test_model_inference_docs_snippets.py
  tests/test_model_inference_docs_pages.py` — the pages still show every tested snippet and use
  no old name (I edited ChatPage + OpenAiApiPage).
- `cd apps/screamingface-engine && uv run pytest tests/unit/test_chat_docs_page.py` — the OpenAI
  guide still states every documented limit.
- Manual: `npm run dev`; confirm the two groups render, Query a fusion renders with working
  prev/next, and the renamed label shows.

## Acceptance

- How-to guides sidebar shows Evaluations and Chat queries groups with the specified children.
- Query a fusion page live, reusing tested snippets, linking to the Chat reference.
- OpenAI guide labelled "OpenAI-compatible Client", URL unchanged, all doc tests green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus live-review additions —
  - `public-docs/src/navigation/sf-client.ts` — Evaluations + Chat queries groups (community cache moved into Evaluations); `openai-api` label → "OpenAI-compatible Client (beta)".
  - `public-docs/src/pages/sf-client/guides/QueryAFusionPage.vue` — NEW guide, with bullet lists for the reply fields / messages form / streaming / cost.
  - `public-docs/src/pages/sf-client/guides/OpenAiApiPage.vue` — title → "OpenAI-compatible Client"; Beta warning `<Note>` under the title; Limits list grouped under six `<h3>` categories.
  - `public-docs/src/pages/sf-client/api/ChatPage.vue` — cross-link label + garbled `stream:` fragment fix.
  - `public-docs/src/router/index.ts`, `public-docs/CLAUDE.md` — route + route-table row.
- **Commits:** see PR for `OME-2105` (branch `OME-2105-regroup-guides`).
- **Gates:** `public-docs` `npm run build` (vue-tsc + vite) ✓, eslint clean; `packages/screamingface` docs tests 24 passed; `apps/screamingface-engine` `test_chat_docs_page.py` 4 passed.
- **Deviations:** the two chat docs pages already existed (OME-1963 / #1937 merged before work started), so the unit pivoted from "write two new pages" to a how-to-guide regroup + one new on-ramp guide, plus beta marking, Limits categorisation and bullet-list polish added during live review. Prettier was run once by mistake and fully reverted (no repo-wide reformat landed).

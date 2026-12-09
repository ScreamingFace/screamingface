---
id: OME-2124
linear_url: https://linear.app/openmined/issue/OME-2124/bug-sfmodel-refuses-web-search-so-chat-calls-cannot-turn-off-default
status: done
type: bug
priority: none
labels: []
parent: none
created: 2026-12-05
closed: 2026-12-09
---

# sf.Model refuses web_search, so chat calls cannot turn off default web search

A chat call searches the web by default on a model route that can search, and the chat guide
says `web_search=false` on a model turns that off. `sf.Model` refused the parameter, so a chat
call built from it could not opt out. The SDK now accepts exactly `web_search=False` on a model,
a Judge and a field writer.

Reported as GitHub issue #2272 and fixed by PR #2274, an outside contribution. Linear is the
status authority. Work ledger: `docs/work/2026-12-05-model-web-search-off.md`.

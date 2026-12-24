---
ticket: OME-1903
stack: scoreboard
status: in_progress
started: 2026-12-06
finished:
---
# OME-1903 — Show declared models in fusion rows

## Intent
Make the models used in a fusion readable from the leaderboard, using existing declared model evidence and the current portal design. Begin with a local preview; the ticket does not define placement or expansion behavior.

## Planned changes
- Design investigation and local preview with public production data.
- Proposed specification and implementation plan in docs/spec and docs/plan.
- After design selection: ranked response model projection, server-rendered table and JavaScript rendering, shared styling, targeted API/portal tests.

## Test plan
- Preview desktop/mobile and light/dark, keyboard expansion and working Run menus.
- Verify exact ranked-row identity when obtaining production model evidence.
- Implementation checks: reported/missing models, same-model fusions, multiple providers, long lists, escaping, private-board boundaries and no-JavaScript parity.

## Acceptance
- Fusion models are accessible without reading the raw recipe.
- Declared distinct model names do not claim number of fusion members or execution roles.
- Existing columns, Run actions and ranking remain intact.

## Outcome
- Implemented the optional public-ranked fusion declaration and native disclosure in server/browser rendering. No migration, extra model query or per-row request.
- Added API/HTML and browser-unit coverage. Adapted two existing rank checks to read identity from the submission link now that cells intentionally contain model text; assertions retained and exact changes recorded in the approval manifest.
- Scoreboard and repository gate runners both green on 21 December; PostgreSQL-only cases remain skipped locally and are delegated to CI.
- Local preview: http://localhost:9298/benchmarks/ifeval/ (actual application, in-memory copy of 39 public IFEval rows; all seven fusion declarations matched by revision, timestamp, score and recipe). Temporary captures and preview server stay outside tracked source.
- Desktop 1440px/mobile 390px, light/dark visually checked. Keyboard, touch (44px targets), no-JavaScript disclosures, sorting, Run open/Escape and page overflow checks passed. Browser-only analytics was blocked during checks; its blocked-resource console message is expected.
- CodeGraph self-review: traced get_leaderboard → exact source-row member read → _ranked_entry → server bootstrap/_community_cells and renderBody. Confirmed privacy recheck, selected revision, existing page bounds, no additional model read, text escaping, and no inferred roles/names. No remaining actionable finding in this pass. This was a self-review, not an independent review loop.
- Commit/PR: draft PR #2454; initial implementation commit `6b77b3a8f`. No merge or deployment performed.
- Remaining limitations: only explicit fusion declarations receive the control; omitted model data is unavailable. The list describes declarations, not verified execution or topology. Wider naming and E30 model identity remain outside this task.

## Resumed — 11 December
- User confirmed model visibility should proceed separately from abbreviation work. Updated Linear scope and related OME-2145 without adding a blocker.
- Confirmed on current origin/main that the ranked route already reads exact-row model declarations for classification; no per-row fetch or new migration is needed for the planned projection.
- New layout-only prototype: http://localhost:9293/; files in /tmp/ome1903-model-preview. Clearly labelled illustrative data, limited to submission/model disclosure columns, not a production implementation.
- Checked native disclosure via keyboard and click; desktop 1440px and mobile 390px, light/dark screenshots visually inspected, page overflow absent (table scrolls horizontally).
- Presentation remains a proposal. No production code, commit or PR created.

## Design preview evidence

### Current-style mock — 13 December
- User requested the accepted disclosure in the current leaderboard style with actual data.
- Captured the deployed public IFEval page, its CSS/JavaScript/fonts and 34 ranked rows. Seven rows are explicitly classified as fusions. Public history and `/v1/public/scores/{id}` supplied each model list; matched spec ID, revision, score, timestamp and recipe against the displayed row. No names inferred from submission labels.
- Interactive mock: http://localhost:9294/benchmarks/ifeval/#models. Captures, manifest and additive mock scripts are in `/tmp/ome1903-real-preview`, outside the repository.
- Preserved deployed chart, column widths, compact text, ranks and Run menu; added a preview-only before/after toggle and example jump. Analytics/signup traffic disabled in this local copy. No public writes or Linear mock upload.
- Checked 1440px desktop and 390px mobile, light/dark, keyboard and emulated touch disclosure, before/after toggle, sorting, Run/Escape, all seven displayed lists against captured evidence, and no page-wide overflow. Table retains its existing horizontal scroll. Screenshots visually inspected.
- This is still a layout mock, not production implementation or a new test suite.

### Earlier preview — 6 December
- Isolated worktree based on origin/main e96a0a2d4.
- Preview: http://localhost:9287/ome1903/ (temporary HTML/JS and public snapshot outside the repository).
- 27 production IFEval rows, six explicitly classified fusions. Each fusion's public score detail was matched by revision, timestamp and score, then its recipe was compared with the ranked row. All six report models.
- Production still exposes the older path-based history URL; the newer query-based URL returned 404 during this read. No production writes.
- Desktop 1440 px and mobile 390 px, light/dark visually checked. Horizontal scrolling stays inside the table. Model disclosures work with Enter; exact route lists equal source data; all-rows mode preserves 27 rows; Run menu opens and Escape closes it.
- Six fusion rows at desktop: current contents 424 px, visible names 710 px, compact disclosure 556 px. The preview uses a wider 1140 px wrapper to keep the comparison and Run actions visible; it is not a pixel-identical production screenshot or a row-compaction implementation.
- No production code, tests, commit or PR yet. Next step is choosing the presentation before implementing the optional ranked-response field and matching server/client rendering.

## Implementation resumed — 21 December
- User approved implementation of the current-style fusion lineup mock. Existing worktree fast-forwarded to origin/main `25a5df4b7`; unrelated shared-checkout work preserved.
- Scope: optional public-ranked `declared_models`, exact source-row identity, native count disclosure with full routes in server/client HTML, missing-data fallback, no extra query or migration.
- Validation planned: RED tests for exact-run/revision association, stable deduplication, privacy, server/browser parity, hostile text, desktop/mobile light/dark, keyboard/touch and Run coexistence; full scoreboard/repository gates and CodeGraph review.

## Display cleanup — 21 December
User approved hiding only the leading `openrouter/` in displayed model names, retaining the publisher and exact route on hover. Stored/API values, distinct-route counting and run recipes stay unchanged. Update both renderers and validate the refreshed local preview before any PR update.

## Independent review loop — 21 December
- User requested review rounds for their own PR #2454. Verified GitHub identity/author: FilipBolt. Pinned base: `25a5df4b76b0662c637cd399fe642d69d5e8f777`; published head: `6b77b3a8f063cfbd06986e6c9ac2c94ba70a097a`, plus the approved local prefix cleanup.
- Review boundary: exact-run fusion model declarations, public/private behavior, SSR and enhanced rendering, native disclosure, shortened OpenRouter labels with complete hover routes, count/identity preservation, existing ranking/actions. Excludes naming standards, topology, E30 schemas, migrations and unrelated defects.
- Fresh CodeGraph reviewers inspect the full frozen change; a separate corrector handles only verified bounded findings. Two clean passes requested as review rounds; no marking ready, merging or deployment in this loop.

### Review results
- Frozen implementation/config diff SHA256: `4d5a2f7551546d25d85af05e8f2737bd89d5493fa8433a87b1bdb80bcec61a1f`, full change against pinned base `25a5df4b7`.
- Round 1: independent fresh reviewer, CodeGraph index/source verified; 64 focused Python tests and 52 JS tests passed, 31 PostgreSQL-dependent cases skipped locally. No verified actionable findings.
- Round 2: separate fresh reviewer on the same full snapshot; 86 focused Python tests and 51 JS tests passed, 31 PostgreSQL-dependent cases skipped locally. Independently checked desktop/light, mobile/dark, keyboard and no-JavaScript disclosure. No verified actionable findings.
- Two consecutive clean passes; no corrector or scope expansion was needed. Coordinator's full scoreboard and repository gates passed on the reviewed snapshot. Earlier published head's PostgreSQL CI passed; the prefix-cleanup commit must receive its own CI result.
- Display cleanup validation: 15 API/HTML and 6 JS tests passed; all supported themes/sizes and no-JavaScript labels retain full exact hover routes. Screenshots updated for the reviewed display. The default HEAD append-only check cannot parse a JS test append; the full gate run used the pinned PR base, matching CI and preserving all prior tests.
- Draft status retained. No ready transition, merge or deployment authorized by this review loop.

## Remove redundant note — 21 December
User explicitly requested removing “Declared by the submitter; not verified execution.” Keep the declared-model count, shortened visible names and full hover routes. Remove the paragraph from both renderers and its unused style; adapt the existing structural assertions to the approved layout. Validate locally before updating PR #2454. The earlier independent passes covered the preceding version.

Validation: all required scoreboard gates passed after the removal, including formatting, types, coverage and portal tests. The 15 focused API/HTML tests and 6 model-disclosure tests passed. Local desktop/mobile light/dark and no-JavaScript previews show the list without the paragraph; full routes remain available on hover.

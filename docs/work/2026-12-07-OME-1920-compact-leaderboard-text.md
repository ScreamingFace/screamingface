---
ticket: OME-1920
stack: scoreboard
status: done
started: 2026-12-07
finished: 2026-12-07
---
# OME-1920 — Compact leaderboard names without reducing padding

## Intent
Implement Irina's 7 December feedback: preserve table padding, cap submission display at 25 characters and author display at 20, and expose full values on hover. The user explicitly approved this direction. Include keyboard and touch disclosure while retaining destination links and full evidence.

## Planned changes
- Portal compact-text helper and styles, ranked community/external renderers and benchmark script loading.
- Server-rendered board content parity and static asset allowlist if necessary.
- New structural backend and Node tests; explicitly wire the new portal test into gates/CI.
- Spec, plan and task mirror; temporary production-data local demo.

## Test plan
Character boundaries, Unicode, escaping, full labels and preserved links; no extra disclosure for short text. Initial HTML and client rows agree. Hover/focus/touch disclosure, Escape/outside dismissal, mobile scrolling, unchanged table padding and Run controls. Full scoreboard gates before committing.

## Acceptance
25-character submission and 20-character author previews, including ellipsis. Full values remain accessible. Names remain linked to the same destinations. No API, ranking, model-naming or padding change.

## Outcome
Implemented the planned portal helper/styles, community and imported row integration, server-rendered parity, new tests and gate/CI wiring. No static-asset allowlist change was needed.
- Full scoreboard gate runner passed: Ruff, formatting, Pyright, Python suite with 93% coverage, and all portal Node suites.
- New tests: 4 Python cases and 9 Node cases, covering boundaries, Unicode, escaped full content, preserved link attributes, hover, touch pinning, Escape/focus restoration and idempotent initial enhancement.
- Local preview uses 25 public LabBench2 TableQA2 Image rows captured on 7 December. At 1440px viewport, table body shrank from 2667px to 1767px; typical row height 108px to 71px. Cell padding remains 12px 16px. Horizontal table scrolling remains available.
- Playwright verified desktop/mobile (1440 and 390px), both themes, hover-to-panel movement, touch disclosure, keyboard link access/Escape, outside dismissal, sorting and no-JavaScript disclosure. Mobile full-text panel remained within the 390px viewport.
- CodeGraph traced compact_parts through _authors/_community_cells/_external_cells and renderBody through both browser renderers. Diff review corrected column overlap, preserved author link rel attributes and used a flow-content wrapper for native details.
- Wisdom review: isolated display changes; no schema, API or ranking contract change; original public labels, URL validation and escaping retained. Existing tests unchanged. Python/JS rendering each need a small helper because initial HTML and client sorting are separate paths.
- Commit message: feat(scoreboard): compact ranked submission and author previews. Draft PR follows this commit; Linear completion remains governed by merge automation.

## Deviations
No product-scope deviations. Native ellipsis disclosure supplies keyboard/touch and no-script access alongside the requested hover behavior. Public snapshots and browser screenshots remain under /tmp, outside the repository. PostgreSQL-only cases remain for CI; this change adds no database logic.

## Independent review loop — 7 December

Scope: full PR #2291 versus pinned base 5ae779fbe81a61d398e9f914c6b7a6519daf6653. Starting head 2bb8609918f2ce278ba66f17bb5c163c4eed988d; clean task worktree. Ownership confirmed as FilipBolt. User requested review/fix loop; bounded fixes, commits and updates to this draft are authorized. No publishing-ready, merge, external comments or scope expansion. Acceptance and exclusions remain those in the approved spec.

Round 1: fresh independent CodeGraph-assisted reviewer found no remaining verified actionable findings within scope on 2bb8609918f2ce278ba66f17bb5c163c4eed988d. No correction round required.
- Checked worktree-local CodeGraph traces through server and browser community/imported rendering.
- Passed 49 Node tests (clipping, disclosure, imported results, author formatting, revision switching) and 85 Python tests (clipping and server-rendered board behavior).
- Chromium desktop/mobile checks passed: hover persistence, keyboard access, Escape/focus restoration, touch toggle, outside dismissal, viewport positioning and native no-script disclosure. Light/dark screenshots inspected. Full author links, including authors beyond the visible prefix, preserved.
- Limits: emulated mobile touch; no physical devices, Firefox or Safari. Public LabBench2 fixture plus synthetic long imported names/linked authors.
- Existing remote Python 3.12/3.13 tests and PostgreSQL regressions passed. Initial CodeQL, preview-disable and CI cost report failures were GitHub installation API rate limits. Preview-disable and cost reports passed on retry. GitHub refused retry of its default-setup CodeQL run; this review-record-only commit gives it a new run. CodeQL completion remains a remote validation prerequisite; no gate is waived.
- No production/test edits, broader findings, scope decisions or deferrals. PR remains draft. Review covers the unchanged implementation; this follow-up changes only this record.

## Status reconciliation — 13 December

PR #2291 merged on 8 December as `3c82aa0789dfbe9bc5d1a9680495b325e3f3f1ec`
(`feat(scoreboard): compact ranked submission and author previews`). Checked the
latest Linear feedback against the merged PR and current main: 25-character
submissions, 20-character authors, original padding and full linked values on
hover/keyboard/touch. Current compact-text Node suite passed (9 tests).
Reconcile stale Linear and task-mirror statuses to Done; no product changes.

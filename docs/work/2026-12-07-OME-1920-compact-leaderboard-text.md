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

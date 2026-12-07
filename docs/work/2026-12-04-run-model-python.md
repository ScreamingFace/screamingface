---
ticket: OME-2083
stack: scoreboard
status: done
started: 2026-12-04
finished: 2026-12-04
---

# Run model Python — call a submission's model on your own question

## Intent

Add Run model → Copy Python to the existing approved Run-menu grid. The owner approved
this next step on 4 December. Colab remains separate and does not block this action.

## Planned changes

- Shared snippet builder in `apps/scoreboard/portal/leaderboard-logic.js`.
- Run-model action in `portal/run-menu.js`, using the existing grid and button styling.
- Extend menu behavior tests; add structural Python snippet validation.
- Keep the OME-2083 mirror open for Colab; add this implementation to its record.

## Test plan

- Captured and uncaptured rows copy chat code, independently of replay availability.
- Opening/copying performs no evaluation or chat request.
- Exact recipe survives quotes, backslashes, newlines and Unicode in valid Python.
- Keyboard focus, clipboard success/failure, raw copy and replay retain their contracts.
- Verify the SDK's existing extraction of a Candidate from an evaluation without network calls.
- Full scoreboard gates; desktop/mobile previews in light and dark themes.

## Acceptance

The approved menu shows a second grid row, Run model, labelled Your questions · may incur
costs. Copy Python calls the row's Candidate through the existing SDK chat API. Colab is
not required or offered in this increment. Existing replay and coding-agent actions work.

## Outcome

- **Actual files:** shared snippet and menu code; menu/unit tests; updated replay integration
  assertions and exact-blob test manifest; spec, plan and existing OME-2083 mirror. The later
  preview refinement also changes menu CSS; no API, SDK, database or dependency changes.
- **Commit:** `feat(scoreboard): copy Python to run a submission model`.
- **Red/green:** six menu assertions and four Python snippet cases failed before the new
  action/builder. All 22 menu tests and four snippet cases now pass. Four existing integration
  assertions needed the additional Copy Python action; existing replay/raw/agent checks remain.
- **Gates:** full scoreboard gate runner passed against `95a8a0d9b`: append-only approvals,
  Ruff/format, Pyright, full pytest with coverage, and every required Node suite. The existing
  SDK model-rule suite also passed (28 tests), including evaluation-to-Candidate extraction
  and rejection of an evaluation without a Candidate. No paid calls were made.
- **Preview:** actual FastAPI app with synthetic model/fusion and captured/uncaptured rows
  on localhost:9283. Desktop 1440px and mobile 390px in both themes visually inspected after
  animations settled. Copy feedback, correct focus, Escape and layout passed; simulated touch
  at 320px also verified the denied-clipboard selection fallback. Browser automation closed.
- **Self-review:** isolated CodeGraph index matched the two changed source files byte-for-byte;
  traced `renderRunCell` → `createCell` and manually checked the dynamic `L.runModelSnippet`
  export/call and shared clipboard callback. No actionable issue found. This was a coordinator
  self-review, not an independent review loop.
- **Wisdom:** reuse the SDK's existing model extraction rather than duplicate URL4 parsing;
  one shared snippet supports the later OME-2030 page. Submission text stays a Python literal.
- **Deviations:** none. This unit is done; OME-2083 remains open for its Colab destinations.

## Owner-requested preview refinement

- Three consistent sections now pair the named copy action with an explanation, a two-line
  literal excerpt and an expandable full payload. Buttons say Copy replay code, Copy model
  code and Copy prompt. The intro explains that copying does not execute anything.
- One preview helper inserts only text; full previews exactly match their clipboard payloads.
  Unavailable replay has no preview. Shared copied/failure feedback stays intact.
- Desktop 1440px and mobile 390px inspected in light/dark; 320×600 expansion, keyboard
  navigation and clipboard denial checked. The manual fallback now scrolls into view in
  the taller popup. All controls retain at least 44px targets, with no horizontal overflow.
- 35 targeted menu/integration tests pass, including exact preview equality and unavailable
  replay. Full scoreboard gates passed; pre-push reruns them on the committed revision.
- CodeGraph traces createCell → actionSection → payloadPreview and preview repositioning;
  shared clipboard callbacks and dynamic snippet exports checked directly in source.
  This remains self-review, not an independent review loop.

## Compact mixed layout

The owner requested a more compact layout close to the original: three stacked rows
with labels on the left and copy buttons on the right, plus one-line expandable previews.
The popup is slightly wider on desktop. The repeated intro is removed, captions are
shortened, and footer controls share a row. Full payloads remain unchanged.

Desktop 1440px and mobile 390px inspected in both themes: the collapsed popup is 381px
tall versus 693px previously, with no horizontal overflow. All three full previews match
the clipboard; keyboard expansion/Escape and the denied-clipboard fallback pass at
1440px and 320px. 35 targeted tests pass; pre-push reruns the full scoreboard gates.

## Final preview simplification

Removed truncated inline snippets at the owner's request. Collapsed rows now offer
Preview Python / Preview prompt; expansion still reveals the exact clipboard payload.
Removed the unused excerpt generation and CSS. Existing preview/copy tests cover this
behavior; no new tests or payload changes are needed for the presentation-only edit.

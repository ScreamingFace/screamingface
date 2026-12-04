# Run model Python implementation

Spec: `docs/spec/2026-12-04-run-model-python.md`.

1. Add failing menu tests for the new action and changed first available focus target.
   Preserve existing replay/raw/agent assertions; identify controls by accessible label.
2. Add structural Python tests that parse and execute the generated snippet with a fake
   public SDK, verifying the exact recipe and chat arguments without paid calls.
3. Add a shared `runModelSnippet` builder and the second row to the existing Run grid.
4. Record exact test-file transitions for the owner-authorized menu behavior change.
5. Run scoreboard gates and the existing SDK extraction tests; inspect desktop/mobile,
   light/dark previews and clipboard/keyboard behavior before opening a draft PR.
6. Update the existing task mirror and ledger, retaining OME-2083's remaining Colab scope.

## Preview refinement

1. Share one expandable preview component across the three actions; use the same string
   for the full preview and clipboard. Show a short literal excerpt while collapsed.
2. Group each preview with its labelled copy action and concise destination description.
3. Adapt layout assertions and verify preview/clipboard equality and unavailable replay.
4. Check desktop/mobile, both themes, expansion, keyboard and clipboard fallback; rerun gates.

## Compact mixed layout

Retain stacked actions with horizontal label/button pairs. Widen the desktop popup
slightly, shorten captions, collapse excerpts to one line, and align footer controls.
Preserve exact payloads and validate layout, expansion, clipboard and keyboard behavior
at desktop/mobile sizes before PR update.

Final refinement: remove excerpt generation and its CSS, retain labelled disclosures
and full previews, then check both themes/screen sizes and existing interaction tests.

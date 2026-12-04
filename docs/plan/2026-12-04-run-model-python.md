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

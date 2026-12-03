# Coding-agent prompt implementation

1. Append failing prompt/integration tests to the existing Run-menu suite.
2. Add a pure prompt builder and the separate coding-agent section, reusing copy feedback.
3. Style the secondary button/section with existing SFDS tokens and phone stacking.
4. Extend the old whole-button-list expectations for the explicitly requested new action;
   record exact blob transitions. Keep every replay and raw clipboard assertion.
5. Validate generated Python with a local SDK stub, then actual assets in a mixed-data preview.
6. Run scoreboard gates, trace affected paths with CodeGraph and inspect the diff.
7. Commit and open a draft PR targeting OME-2083-run-menu until #2248 merges. Keep both
   changes separately reviewable; do not mark ready or merge without the owner asking.

# Opt-out return plan (OME-2147, OME-2148)

1. `apps/scoreboard/portal/analytics.js`: add `wantsReturn()` and `returnUrl()`. `applySelfExclusion()` catches blocked storage, returns when asked, and otherwise hops as before. `selfExclusion()` keeps its shape and skips the hop when a return is asked.
2. New `tests/portal/analytics-return.test.js`, named in `scoreboard-tests.yml` and `.claude/sdlc.local.md`. Existing tests are untouched (append-only).
3. `public-docs/index.html`: the same branch in the inline snippet, production host only.
4. Gates: the scoreboard stack via pre-push on CI's Python (3.13), and all portal tests.
5. PR `OME-2147-optout-return` with `Refs: OME-2147` and `Refs: OME-2148`, for the SF team's review. After merge, Irina promotes, and OpenMined's tools site then marks both hosts as "return".

# OME-2128 — Implementation plan

1. Update the existing Run-menu test harness with deterministic animation frames, rectangle/ancestor geometry and computed overflow. Replace two old dismiss-on-small-scroll assertions with the owner-approved contract; retain other dismissal and clipboard assertions.
2. Add regressions for vertical/horizontal scrolling, clipping, sticky navigation, internal scroll, disconnected anchors, coalescing and canceled frames after close/switch.
3. Confirm regressions fail against current production code, then promote the approved prototype's bounded scroll behavior into `portal/run-menu.js`.
4. Run all scoreboard gates, trace affected callers with CodeGraph and inspect the final diff. Verify actual production assets in local desktop/mobile light/dark previews and native/fallback popovers.
5. Record validation, commit and open a draft PR. Keep deployment and merge outside this unit.

# OME-1920 implementation plan

1. Add failing boundary/Unicode/rendering tests for compact text and full linked content.
2. Implement a focused compact-text component: prefix plus native ellipsis disclosure, enhanced hover/focus/touch positioning and dismissal.
3. Integrate with ranked community and external rows and initial server-rendered board HTML. Keep padding intact and URLs unchanged.
4. Exercise all targeted Node/Python tests, then full scoreboard gates.
5. Serve a local production-data demo, inspect desktop/mobile light/dark, interaction and no-JavaScript behavior.
6. Trace affected rendering paths with CodeGraph and check diff/test evidence. Fix verifiable issues; prepare draft PR only after local preview verification.

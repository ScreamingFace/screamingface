# Citation implementation plan

1. Add failing renderer and server-HTML tests for exact citation text, absent data,
   safe rendering, source integration, copy outcomes and revision clearing.
2. Add a small citation renderer using the portal's existing copy helper. Mount in
   Sources where available, or in one fallback Sources fold below the description.
3. Add escaped server HTML for the no-JavaScript preview; no server copy button.
4. Add responsive styles and register the browser module and its named test gate.
5. Run focused and full scoreboard gates, trace affected paths with CodeGraph, and
   inspect a local preview of IFEval, HLE and AIME on desktop/mobile in both themes.
6. Commit and open a draft PR under OME-1493. Keep the broader ticket open and state
   precisely what this slice delivers. No merge or production action.

---
id: OME-1978
linear_url: https://linear.app/openmined/issue/OME-1978/serve-enigmaevals-3-held-out-puzzles-as-a-new-revision
status: done
type: feature
priority: medium
labels: [screamingface-engine, agentic]
parent: OME-1828
created: 2026-11-20
closed: 2026-12-02
---

# Serve EnigmaEval's 3 held-out puzzles as a new revision

EnigmaEval (OME-1874) serves 1,158 of its 1,161 puzzles; three are held out because each was
over the 8,000,000-byte Case cap with its pictures inline. The team chose the host floor on
24–25 Nov (OME-1971): every sealed Case fits the smallest limits of the hosts OpenRouter can
pick, so a picture is at most 5,242,880 bytes of base64 and 8000 px a side. Adding Cases to a
published Benchmark moves its Case Digest, so it is always a new revision.

After OME-1970 raises the Case cap, in one revision: drop the three ids from the held-out
constant; shrink the two tall Puzzle Potluck pictures (rows 257, 258) at import until each fits
both picture limits, a declared deviation; seal the seven-scan PuzzledPint puzzle (row 283)
unchanged; re-seal on linux/amd64, check the other 1,158 Cases' case-set digest is unchanged
(`58b8cd38…`), and bump the published revision.

| Puzzle | Pictures | Size | Longest side | What happens |
| -- | -- | -- | -- | -- |
| `…20eb8` (Puzzle Potluck, row 257) | 1 | 9.69 MB | about 9124 px | Shrunk to at most 5,242,880 bytes and 8000 px |
| `…20eb0` (Puzzle Potluck, row 258) | 1 | 11.99 MB | about 10352 px | Shrunk to at most 5,242,880 bytes and 8000 px |
| `…20fa8` (PuzzledPint, row 283) | 7 card scans | 20.37 MB together, largest scan 4.27 MB | under 8000 px | Unchanged |

Blocked by OME-1970 (the Case cap raise) and OME-1971. Related: OME-1874, OME-2036.

- 2026-12-02: built on OME-1970 PR 9. All 1,161 puzzles served; the two Potluck pictures shrunk
  to 1054×6215 and 946×6589 px (each under 5,242,880 bytes of base64); row 283 as stored.
  Re-sealed on linux/amd64 (Case Digest `eb9bc559…`; the other 1,158 keep `58b8cd38…`); published
  revision `863b8c98762520a2` → `d2772452f1a9076a`. Full-set load 1,720 MiB peak, under 2,560 Mi.

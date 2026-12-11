---
id: OME-2159
linear_url: https://linear.app/openmined/issue/OME-2159/split-each-leaderboards-benchmark-description-into-a-one-line-summary
status: done
type: task
priority: medium
labels: [scoreboard, agentic, design-session]
parent: OME-1915
created: 2026-12-09
closed: 2026-12-09
---

# Split each leaderboard's Benchmark description into a one-line summary and labelled sections

A leaderboard page printed a Benchmark's whole description as one paragraph of up to about
2,500 characters, folded to three lines, and readers skipped it. A Benchmark can now publish a
**Benchmark Overview**: one summary sentence, an optional caveat, up to four facts, titled
sections, the answer format with example replies, and the canary.

One PR across three landings:

- **Engine:** the overview type and its limits, the `overview` catalogue key (served only when
  declared), and the text for EnigmaEval and HealthBench Professional. No description, published
  revision or fingerprint changes.
- **Scoreboard:** the seed copies the block into one nullable JSON column (migration 0029) and
  the API serves it; the page shows the summary, a facts strip, the caveat and one fold per
  topic. A Benchmark without an overview looks exactly as before.
- **Client SDK:** the local seed carries the block as one key.

Related: OME-2036 (per-Benchmark differences from the references), OME-1985 (the three-line
fold this builds on). Still to do after merge: write overviews for the other Benchmarks.

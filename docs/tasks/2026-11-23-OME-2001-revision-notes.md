---
id: OME-2001
linear_url: https://linear.app/openmined/issue/OME-2001/show-on-each-leaderboard-why-a-benchmarks-revision-changed
status: in_progress
type: task
priority: medium
labels: [user-request, scoreboard, agentic, autonomous]
parent: OME-1915
created: 2026-11-23
closed:
---

# Show on each leaderboard why a Benchmark's revision changed

A reader who switches a leaderboard's revision dropdown sees the same description and no
reason, so they cannot tell whether old results still compare. One stack of three PRs:

- **PR 1, Engine:** each Benchmark lists its previous revisions as the live leaderboard lists
  them (snapshot of 2 Dec 2026) and carries one short note per revision, at most 120
  characters. A note on an id that is not one of the Benchmark's revisions stops the Engine at
  start. The catalogue serves the notes. No published revision moves. Merged 4 Dec 2026
  ([#2218](https://github.com/ScreamingFace/screamingface/pull/2218)).
- **PR 2, scoreboard backend:** the seed job stores each note on its revision record, and the
  revisions API returns it. A deploy that sends no note keeps the stored one, and the deploy log
  names a Benchmark whose current revision has older ones but no note.
- **PR 3, the page:** the note changes with the dropdown, and the description keeps only what
  is true for every revision.

The first attempt, [#2007](https://github.com/ScreamingFace/screamingface/pull/2007), held one
note for the current revision only; it was closed on 1 Dec 2026 for this redesign.

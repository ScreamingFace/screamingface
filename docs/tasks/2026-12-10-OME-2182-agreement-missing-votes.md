---
id: OME-2182
linear_url: https://linear.app/openmined/issue/OME-2182/count-missing-model-votes-as-disagreement-in-sfagreement
status: done
type: bug
priority: high
labels: [bug, screamingface-engine, agentic, autonomous]
parent: none
created: 2026-12-10
closed: 2026-12-14
---

# Count missing model votes as disagreement in `sf.agreement()`

Filed by Irina (GitHub issue #2368). `sf.agreement()` divided by the number of readable votes. A
member that timed out or gave an answer that could not be read was left out of the count, so one
readable answer out of three gave agreement 1.0, and an agreement gate (`sf.escalate_if`,
`sf.Gate`) did not escalate. This reportedly lowered accuracy on three boards.

The fix is in the Engine: `mode@1` and `weighted_mode@1` record the score of the failed members
(`Reduction.failed_score`: 1 each, or the failed member's usable weight), and `first_holder@1` /
`max_weight_holder@1` divide by the tally total plus that score. A member that a skip-Gate did not
select was not asked, so it does not count. The SDK only reads the number; its README and
CHANGELOG say what changed.

Ledger: `docs/work/2026-12-10-agreement-missing-votes.md`.

## Close

- Merged: PR #2370, squash commit `1649fb951` on 2026-12-10.
- Linear: Done on 2026-12-14, with the close comment. Labels added at close: `bug`,
  `screamingface-engine`, `agentic`, `autonomous`.

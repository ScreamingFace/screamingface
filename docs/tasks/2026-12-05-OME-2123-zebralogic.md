---
id: OME-2123
linear_url: https://linear.app/openmined/issue/OME-2123/host-the-zebralogic-logic-grid-puzzles-as-a-benchmark-scored-the
status: done
type: feature
priority: medium
labels: [user-request, screamingface-engine, agentic]
parent: OME-1299
created: 2026-12-05
closed: 2026-12-07
---

# Host the ZebraLogic logic-grid puzzles as a Benchmark, scored the authors' way

[ZebraLogic](https://arxiv.org/abs/2502.01100) grid mode as one local inspect Task,
`zebralogic`: the 1,000 puzzles of the gated `allenai/ZebraLogicBench-private` at its pinned
commit, the authors' own prompt builder and JSON reader copied from
[ZeroEval](https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059),
graded in code with no judge. Puzzle accuracy is the Headline Score; cell accuracy, the
no-answer rate and the four size buckets ride beside it as run metrics.

- Requested on ScreamingFace/screamingface#2271; blocked on the licence question until the
  owner's go-ahead on 2026-12-07 (hosted as ZeroBench is: no licence stated, answers gated).
- A $0 replay of the authors' published replies for four models matched their per-puzzle
  marks on all 4,000 replies and their summary rows exactly.
- Ledger: `docs/work/2026-12-07-zebralogic-grid-local-task.md`

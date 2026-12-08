# ZebraLogic (grid mode)

[ZebraLogic](https://arxiv.org/abs/2502.01100) (Lin et al., 2025) is 1,000 logic-grid puzzles.
N people live in N houses in a row, each with one value per trait (a name, a drink, a pet), and
numbered clues pin down who lives where. Sizes run from 2 houses by 2 traits to 6 by 6, 40
puzzles of each size. The Candidate answers with the filled grid as JSON.

Catalogue id `zebralogic`, OME-2123. A local Task: `inspect_evals` 0.20.0 has no ZebraLogic.
Unlisted for now: off the public catalogue and the leaderboard, but runnable by id, until a
paid run after merge checks it.

## Dataset

- [`allenai/ZebraLogicBench-private`](https://huggingface.co/datasets/allenai/ZebraLogicBench-private),
  config `grid_mode`, split `test`, pinned at `9f39ef490ae924437376657205025f26c0bd1af3`. Gated
  by a click-through, so `prepare` needs a Hub token whose account accepted the terms.
- It holds the same 1,000 puzzles as the public
  [`allenai/ZebraLogicBench`](https://huggingface.co/datasets/allenai/ZebraLogicBench) (identical,
  same order, checked 2026-12-05) plus the filled grids, which the public set blanks to `___`. So
  it is the only source read.
- Licence: neither card states one. Hosted as ZeroBench is (no licence, gated answers). The
  grids stay Grading Material: in the Case's metadata (what the scorer reads) and its target
  (the same grid as JSON text). Neither reaches the Candidate.
- `mc_mode` (3,259 multiple-choice questions on the same kind of puzzle) is not served.

## Prompt

The authors' `apply_lgp_grid_template` from
[ZeroEval @ 8c1485ed](https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059),
copied in `vendor/zeroeval.py`: a worked 3-house example, the puzzle, then an empty JSON grid
(`"reasoning"` plus one object per house, every cell `"___"`). The grid's trait names and house
count shape the template; its values never appear in it. One user turn.

## Scoring

No judge. Per Case (`mark_reply`, a restatement of the authors' single-reply loop in
`zebra_grid_eval.py`):

1. Clean the reply as the authors' harness does when it saves one (the copied `clear_output`):
   `<|endoftext|>`, `<pad>` and `<end_of_turn>` become spaces, then the reply is trimmed.
2. Read the LAST complete `{...}` in the reply, newlines deleted, as JSON (the copied
   `extract_last_complete_json`). It is an answer only if it holds a non-null `solution`.
3. Compare each cell after lowercasing and trimming. A missing house or trait, or an empty or
   null cell, is wrong. A list cell is read by its first item.
4. The Case scores 1.0 only when every cell is right.

Per run (`zebralogic_summary`, the authors' summary row): `puzzle_accuracy` (the Headline
Score), `cell_accuracy` pooled over all cells, `no_answer_rate`, and puzzle accuracy per size
bucket (`small` 2*2 to 3*3 and 4*2; `medium` 3*4 to 3*6, 4*3, 4*4, 5*2, 6*2; `large` 4*5, 4*6,
5*3, 5*4, 6*3; `xl` 5*5, 5*6, 6*4 to 6*6). Fractions, where the authors print percentages.
Beside them, `puzzles_missing_from_cell_accuracy` counts the puzzles whose cells are not in
`cell_accuracy`: a Candidate that abstained with no grade on file has no size or cell count, so
it counts as an unsolved, no-answer puzzle in no size bucket. Normally 0.
These are the columns of the authors' leaderboard table (`zebra_grid_eval.py` L323). Their
`summary.json` also carries an older Easy / Hard split that the table no longer shows (the
commented-out L322); it is not published.

## Named deviations

- **Sampling.** The authors' run scripts ask for greedy decoding with a 4,096-token output cap.
  Their xAI runs, including the 0.926 best score, were in fact sent temperature 0.7 and no cap
  (`src/unified_utils.py` L433-L439 at the pin). The Benchmark runs the Candidate at its own
  settings; a reasoning model needs a far larger cap than 4,096.
- **System message.** The authors' OpenAI-style calls add "You are a helpful AI assistant."; their
  vLLM runs (the paper's Llama-3.1-8B and Phi-3.5 rows) never got it. It is not sent here: a
  Benchmark cannot set the system role, and folding it into the user turn changes the prompt bytes.
- **Replies the authors' code crashes on** (a number or an object in a cell, a list whose first
  item is not text, a `solution` or a house that is not an object) count those cells wrong. Their
  code would raise and stop the run; here such a Case would otherwise fail and leave the
  denominator. A reasoning that is not text also crashes the authors' code; here it is ignored
  and the grid is marked as usual.
- **Failed calls.** The authors count a failed call as a no-answer puzzle. Here a failed Case
  leaves the score and coverage says so (`coverage_declare`): the pooled cell accuracy has no
  cell count for a Case that never answered.

## Fidelity

Replaying ZeroEval's published replies for four models (grok-3-fast-beta,
grok-3-mini-fast-beta-high, Phi-3.5-mini-instruct, Meta-Llama-3.1-8B-Instruct; 4,000 replies)
through this Task gave the authors' per-puzzle marks on every reply and their summary rows
exactly (grok-3-fast-beta: 57.90 puzzle, 67.73 cell, 0.00 no answer). Every one of the 1,000
prompts equals the prompt the authors sent. The record: `docs/benchmarks-fidelity/zebralogic.md`.

## Baselines

- Best in the authors' summary at the pin: grok-3-mini-fast-beta (high reasoning), 92.6 puzzle
  accuracy, 76.5 on XL (April 2025).
- No human baseline is published.

## Run it

```python
import screamingface as sf

report = sf.evaluate(
    sf.Model(model="openrouter/openai/gpt-5.5", params={"max_tokens": 16384}),
    benchmark="zebralogic",
    limit=5,
)
```

The notebook `packages/screamingface/examples/24_zebralogic.ipynb` walks through a run.

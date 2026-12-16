# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages (inspect_ai, datasets),
# absent in the default (extra-less) install the typecheck gate runs against; it is loaded only
# behind `inspect_available()`, like every other module in this package.
"""ZebraLogic, 1,000 logic-grid puzzles answered as a filled JSON grid, as a LOCAL Task.

Each puzzle puts N people in N houses in a row, each person with one value per trait (a name, a
drink, a pet), and gives numbered clues. The Candidate reads the authors' prompt (a worked
3-house example, the puzzle, and an empty JSON grid to fill) and answers once. Plain code marks
the reply cell by cell against the answer grid; no judge.

Execution order, as the importer and the Engine see it:

    1. ``zebralogic()`` → :func:`load_rows`: the ``grid_mode`` ``test`` split of the gated
       ``allenai/ZebraLogicBench-private`` at the pinned revision, in file order, 1,000 rows.
       It holds the same puzzles as the public ``allenai/ZebraLogicBench`` (all 1,000 identical,
       same order, checked 2026-12-05) plus their filled grids, so it is the only source read.
    2. per row, :func:`record_to_sample`: the authors' prompt (``apply_lgp_grid_template``,
       copied), which reads only the grid's trait names and house count, never its values. The
       grid itself becomes private Grading Material: the Sample's metadata (what the scorer
       reads) and its target (the same grid as JSON text, for a reader of the material).
    3. the Candidate answers once per Case, no tools, at its own sampling settings.
    4. at grading, :func:`zebralogic_grid_match` → :func:`mark_reply`: the authors' reply
       cleaning, their reader (the last complete JSON object in the reply) and their cell
       comparison. A puzzle is solved
       only when every cell matches.
    5. at the end of the run, :func:`zebralogic_summary`: the authors' summary row: puzzle
       accuracy (the Headline Score), pooled cell accuracy, the no-answer rate and puzzle
       accuracy per size bucket.

References:
    - Paper: https://arxiv.org/abs/2502.01100 (ZebraLogic, Lin et al., 2025)
    - Dataset: https://huggingface.co/datasets/allenai/ZebraLogicBench-private (gated)
    - The authors' harness (protocol authority, Apache-2.0):
      https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import Metric, SampleScore, Score, Scorer, Target, metric, scorer
from inspect_ai.solver import TaskState, generate

from screamingface_engine.benchmarks.case_records import CANDIDATE_ABSTAINED
from screamingface_engine_inspect.local_tasks.zebralogic.vendor.zeroeval import (
    apply_lgp_grid_template,
    clear_output,
    extract_last_complete_json,
)

# ── pins ───────────────────────────────────────────────────────────────────────────────────
DATASET: Final[str] = "allenai/ZebraLogicBench-private"
#: The puzzles with a grid answer; ``mc_mode`` (multiple-choice questions) is not served.
DATASET_CONFIG: Final[str] = "grid_mode"
DATASET_SPLIT: Final[str] = "test"
#: The dataset's HEAD on 2026-12-05.
DATASET_REVISION: Final[str] = "9f39ef490ae924437376657205025f26c0bd1af3"
#: The rows at the pinned revision; a dataset that grew or shrank would otherwise ship a
#: differently sized Benchmark under the same name.
ROW_COUNT: Final[int] = 1000

#: The authors' first grid column; their prompt builder asserts it.
HOUSE_COLUMN: Final[str] = "House"

#: The authors' four size buckets, "houses*traits" (``zebra_grid_eval.py`` L258-L261 at the
#: pinned commit). Together they cover the 25 sizes 2*2 to 6*6, 40 puzzles each: 320 small,
#: 280 medium, 200 large, 200 XL.
SIZE_BUCKETS: Final[dict[str, frozenset[str]]] = {
    "small": frozenset({"2*2", "2*3", "2*4", "2*5", "2*6", "3*2", "3*3", "4*2"}),
    "medium": frozenset({"3*4", "3*5", "3*6", "4*3", "4*4", "5*2", "6*2"}),
    "large": frozenset({"4*5", "5*3", "4*6", "5*4", "6*3"}),
    "xl": frozenset({"5*5", "6*4", "5*6", "6*5", "6*6"}),
}

#: The score of a solved and an unsolved puzzle.
SOLVED_SCORE: Final[float] = 1.0
UNSOLVED_SCORE: Final[float] = 0.0

#: The whole-run metric's keys. ``puzzle_accuracy`` is the row's ``whole_run_headline``.
PUZZLE_ACCURACY: Final[str] = "puzzle_accuracy"
CELL_ACCURACY: Final[str] = "cell_accuracy"
NO_ANSWER_RATE: Final[str] = "no_answer_rate"
#: Bare abstained Cases: no size and no cell count, so absent from cell accuracy and the buckets.
MISSING_FROM_CELL_ACCURACY: Final[str] = "puzzles_missing_from_cell_accuracy"


class ZebraLogicRowError(ValueError):
    """A dataset row the Task cannot turn into a Case; the build fails, naming the row."""


# ── dataset loader ─────────────────────────────────────────────────────────────────────────
def load_rows() -> list[dict[str, Any]]:
    """Load the ``grid_mode`` ``test`` split at the pinned revision, refusing a wrong size."""

    import datasets  # recorded (and its revision forced) by the importer's Case Source recorder

    loaded: Any = datasets.load_dataset(
        DATASET, DATASET_CONFIG, split=DATASET_SPLIT, revision=DATASET_REVISION
    )
    rows: list[dict[str, Any]] = [dict(row) for row in loaded]
    if len(rows) != ROW_COUNT:
        raise ZebraLogicRowError(
            f"{DATASET}@{DATASET_REVISION} holds {len(rows)} rows, but the Benchmark declares "
            f"{ROW_COUNT}; refusing to prepare a differently sized Benchmark under that name"
        )
    return rows


def record_to_sample(row: Mapping[str, Any]) -> Sample:
    """One dataset row → one Case: the authors' prompt as the input, the grid kept private.

    Raises:
        ZebraLogicRowError: the row lacks an id, a size or a puzzle, its grid is malformed, or
            its stated size disagrees with the grid or falls in none of the authors' buckets.
    """

    puzzle_id: str = _required_text(row, "id", "?")
    size: str = _required_text(row, "size", puzzle_id)
    _required_text(row, "puzzle", puzzle_id)
    solution: dict[str, Any] = _checked_grid(row.get("solution"), puzzle_id)
    if grid_size(solution) != size:
        raise ZebraLogicRowError(
            f"row {puzzle_id}: size {size} disagrees with its grid, {grid_size(solution)}"
        )
    size_bucket(size)  # raises for a size the authors' summary has no bucket for
    return Sample(
        id=puzzle_id,
        input=apply_lgp_grid_template({"puzzle": row["puzzle"], "solution": solution}),
        # WHY the grid twice: the scorer reads it from the metadata, which the Engine's
        # stand-in grading lanes can supply per Benchmark, while the target keeps it as JSON
        # text for a reader of the Grading Material (BTF-3's shape). Neither reaches the
        # Candidate: Grading Material never does.
        target=json.dumps(solution),
        metadata={"size": size, "solution": solution},
    )


def grid_size(solution: Mapping[str, Any]) -> str:
    """The grid's size in the authors' "houses*traits" form: 5 houses, 6 traits → ``"5*6"``."""

    return f"{len(solution['rows'])}*{len(solution['header']) - 1}"


def size_bucket(size: str) -> str:
    """The authors' bucket for a size (``"5*6"`` → ``"xl"``); a size outside all four raises."""

    for bucket, sizes in SIZE_BUCKETS.items():
        if size in sizes:
            return bucket
    raise ZebraLogicRowError(f"size {size} is in none of the authors' size buckets")


def _checked_grid(value: object, puzzle_id: str) -> dict[str, Any]:
    """The row's answer grid, refused unless it is the authors' shape: a ``House`` column first,
    then one text row per house with one cell per column."""

    if not isinstance(value, Mapping):
        raise ZebraLogicRowError(f"row {puzzle_id}: solution must be a grid")
    header: object = value.get("header")
    rows: object = value.get("rows")
    if not isinstance(header, Sequence) or not header or header[0] != HOUSE_COLUMN:
        raise ZebraLogicRowError(f"row {puzzle_id}: the grid's first column must be House")
    if not isinstance(rows, Sequence) or not rows:
        raise ZebraLogicRowError(f"row {puzzle_id}: the grid has no rows")
    width: int = len(header)
    for cells in rows:
        if (
            not isinstance(cells, Sequence)
            or len(cells) != width
            or not all(isinstance(cell, str) for cell in cells)
        ):
            raise ZebraLogicRowError(f"row {puzzle_id}: each grid row needs {width} text cells")
    return {"header": [str(name) for name in header], "rows": [list(cells) for cells in rows]}


def _required_text(row: Mapping[str, Any], field: str, puzzle_id: str) -> str:
    """A row field that must be non-blank text, returned unchanged."""

    value: object = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ZebraLogicRowError(f"row {puzzle_id}: {field} must be non-empty text")
    return value


# ── the marking ────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Marking:
    """How one reply did against one grid: cells right, cells in the grid, and the grid read."""

    correct_cells: int
    total_cells: int
    #: True when the reply held an answer the authors count (a JSON object with a solution).
    parsed: bool
    #: The reply's ``solution`` value as read, or None with no answer.
    answer: object

    @property
    def solved(self) -> bool:
        """Every cell right, the authors' only definition of a solved puzzle."""

        return self.correct_cells == self.total_cells


def mark_reply(reply: str, solution: Mapping[str, Any]) -> Marking:
    """Mark one reply against one answer grid, as the authors' single-reply loop does.

    A restatement of ``eval_model`` in ``zebra_grid_eval.py`` at the pinned commit (L56-L82 and
    L222-L243), which cannot be called per Case, after the cleaning their harness applies when
    it saves a reply. Stages, in execution order:

    0. Clean: the copied ``clear_output`` turns ``<|endoftext|>``, ``<pad>`` and
       ``<end_of_turn>`` into spaces and trims the reply (``"Arnold<end_of_turn>"`` then
       matches ``arnold``).
    1. Key: the grid becomes ``{"House 1": {"Name": "Arnold", ...}, ...}``, every cell one point
       (the authors' ``solution_table``; 5 houses × 6 traits = 30 cells).
    2. Read: the LAST complete ``{...}`` in the reply, newlines deleted, parsed as JSON (the
       copied ``extract_last_complete_json``). It is an answer only when it holds a non-null
       ``solution``; anything else is no answer, every cell wrong.
    3. Compare, cell by cell: a house or trait missing from the answer, an empty or null cell,
       is wrong. A list cell is read by its first item. Both sides are lowercased and trimmed,
       then compared exactly.

    Worked example: grid Arnold/tea/cat and Peter/water/dog (2 houses × 3 traits, 6 cells);
    the reply's last JSON says ``"House 1": {"Name": "  ARNOLD ", ...}`` and House 2's pet
    ``"cat"`` → ``arnold`` matches, the pet does not: 5 of 6 cells, not solved.

    NAMED DEVIATION: where the authors' loop CRASHES, the cell is wrong instead: a cell that is
    a number or an object, a list whose first item is not text, a ``solution`` or a house that
    is not an object (their code raises TypeError, AttributeError or ValueError, which would
    stop their whole run). A reasoning that is not text also crashes the authors' code; here it
    is ignored and the grid is marked as usual (``{"reasoning": null, "solution": <right grid>}``
    is solved). Without it such a reply would fail its Case instead of scoring it, and a failed
    Case leaves the run's denominator. Every reply their code marks is marked the same
    (``test_local_task_zebralogic.py`` pins the results of their code).
    """

    # Stage 0 — clean the reply. WHY "": the authors' clear_output ignores its model_name.
    cleaned: str = clear_output(reply, "")
    # Stage 1 — the key.
    header: list[str] = list(solution["header"])
    rows: list[list[str]] = [list(cells) for cells in solution["rows"]]
    key: dict[str, dict[str, str]] = {
        f"House {index + 1}": {header[column]: cells[column] for column in range(1, len(header))}
        for index, cells in enumerate(rows)
    }
    total_cells: int = len(rows) * (len(header) - 1)
    # Stage 2 — read the reply.
    found: object = extract_last_complete_json(cleaned)
    if not isinstance(found, Mapping) or found.get("solution") is None:
        return Marking(correct_cells=0, total_cells=total_cells, parsed=False, answer=None)
    table: object = found["solution"]
    # Stage 3 — compare.
    correct_cells: int = sum(
        1
        for house, cells in key.items()
        for column, truth in cells.items()
        if _cell_matches(table, house, column, truth)
    )
    return Marking(correct_cells=correct_cells, total_cells=total_cells, parsed=True, answer=table)


def _cell_matches(table: object, house: str, column: str, truth: str) -> bool:
    """One cell of the answer against the key: the authors' rule (L226-L237), with the shapes
    their code crashes on counted wrong (the deviation in :func:`mark_reply`)."""

    value: object = _cell_value(table, house, column)
    # The authors skip a null or empty cell (L228) before reading its type.
    if value is None or (isinstance(value, str | list | Mapping) and len(value) == 0):
        return False
    # WHY a list is read by its first item: the authors' own rule, for a model that answers a
    # cell with candidates (``["Arnold", "Peter"]`` reads as "Arnold").
    predicted: object = value[0] if isinstance(value, list) else value
    # NAMED DEVIATION: a cell that is not text makes the authors' code crash; it counts wrong.
    return isinstance(predicted, str) and truth.lower().strip() == predicted.lower().strip()


def _cell_value(table: object, house: str, column: str) -> object:
    """The reply's value for one house and trait, or None when the reply has no such cell."""

    if not isinstance(table, Mapping) or house not in table:
        return None
    cells: object = table[house]
    return cells.get(column) if isinstance(cells, Mapping) else None


# ── the run's summary row ──────────────────────────────────────────────────────────────────
@metric
def zebralogic_summary() -> Metric:
    """The authors' summary row for the run's graded puzzles (``zebra_grid_eval.py`` L281-L292).

    - ``puzzle_accuracy`` (the Headline Score): puzzles solved over puzzles.
    - ``cell_accuracy``: cells right over cells, POOLED over the run, not a mean of each
      puzzle's share, so a 6×6 puzzle weighs 9 times a 2×2 one, as in the authors' summary.
    - ``no_answer_rate``: puzzles whose reply held no answer, over puzzles.
    - ``small_puzzle_accuracy`` … ``xl_puzzle_accuracy``: puzzle accuracy within each of the
      authors' size buckets. A bucket with no puzzle in the run is left out, never shown as 0
      (the authors' code divides by zero there).

    The authors report percentages to two places; these are fractions, so their 57.90 is 0.579.

    Worked example: five puzzles. A 2*3 solved (6 of 6 cells), a 2*3 with 5 of 6, a 3*4 with no
    answer (0 of 12), a 4*5 with 10 of 20, a 5*5 solved (25 of 25) → puzzle accuracy 2/5 = 0.4,
    cell accuracy 46/69 = 0.667, no answer 1/5 = 0.2, small 1/2 = 0.5, medium 0/1, large 0/1,
    xl 1/1.

    An ABSTAINED Case (the Engine's mark for a Candidate that answered nothing,
    ``CANDIDATE_ABSTAINED`` in the Score's metadata) counts as no answer and no cell right,
    whatever the kept marking says. A BARE abstained Case, one whose Score was never filed, so
    the Engine hands over only the abstain mark (``zero_sample_score(None, ...)``), has no size
    and no cell count: it counts as one unsolved, no-answer puzzle, its cells are missing from
    cell accuracy's denominator and it sits in no size bucket. So the gap shows in the Report,
    ``puzzles_missing_from_cell_accuracy`` counts those puzzles, always published (0.0 when none).
    Worked example: the five puzzles above plus one bare abstain → puzzle accuracy 2/6 = 0.333,
    cell accuracy still 46/69, no answer 2/6 = 0.333, the buckets unchanged, 1 puzzle missing.

    Raises KeyError on a Score that is not abstained and has no size or cell count: only
    :func:`zebralogic_grid_match` writes them, and a puzzle missing from the cell total would
    move cell accuracy silently.
    """

    def compute(scores: list[SampleScore]) -> dict[str, float]:
        puzzles: int = len(scores)
        solved: int = 0
        no_answer: int = 0
        correct_cells: int = 0
        total_cells: int = 0
        bucket_puzzles: Counter[str] = Counter()
        bucket_solved: Counter[str] = Counter()
        missing: int = 0
        for sample_score in scores:
            facts: Mapping[str, Any] = sample_score.score.metadata or {}
            abstained: bool = facts.get(CANDIDATE_ABSTAINED) is True
            if abstained and "total_cells" not in facts:
                # A bare abstain (see the docstring): unsolved, no answer, no cells, no bucket.
                no_answer += 1
                missing += 1
                continue
            is_solved: bool = sample_score.score.as_float() >= SOLVED_SCORE
            bucket: str = size_bucket(str(facts["size"]))
            total_cells += int(facts["total_cells"])
            correct_cells += 0 if abstained else int(facts["correct_cells"])
            no_answer += 1 if abstained or not facts["parsed"] else 0
            solved += 1 if is_solved else 0
            bucket_puzzles[bucket] += 1
            bucket_solved[bucket] += 1 if is_solved else 0
        summary: dict[str, float] = {
            PUZZLE_ACCURACY: solved / puzzles if puzzles else 0.0,
            CELL_ACCURACY: correct_cells / total_cells if total_cells else 0.0,
            NO_ANSWER_RATE: no_answer / puzzles if puzzles else 0.0,
            MISSING_FROM_CELL_ACCURACY: float(missing),
        }
        summary.update(_bucket_accuracies(bucket_puzzles, bucket_solved))
        return summary

    return compute


def _bucket_accuracies(puzzles: Counter[str], solved: Counter[str]) -> dict[str, float]:
    """Puzzle accuracy per size bucket, keyed ``small_puzzle_accuracy`` … ``xl_puzzle_accuracy``;
    a bucket with no puzzle in the run is left out, never shown as 0."""

    return {
        f"{bucket}_puzzle_accuracy": solved[bucket] / puzzles[bucket]
        for bucket in SIZE_BUCKETS
        if puzzles[bucket]
    }


# ── the scorer ─────────────────────────────────────────────────────────────────────────────
@scorer(metrics=[zebralogic_summary()])
def zebralogic_grid_match() -> Scorer:
    """Grade one reply: 1.0 when every cell of the grid is right, else 0.0 (:func:`mark_reply`).

    The Score's metadata carries what the run's summary pools: the puzzle's size, its cells
    right and in total, and whether the reply held an answer. The answer is the reply's grid as
    read; the explanation says how many cells were right, never which or what they hold.

    Raises KeyError on a Case with no ``solution`` in its metadata: every real Case carries
    one, and grading against a guessed grid would be a wrong score with no failure anywhere.
    """

    async def score(state: TaskState, target: Target) -> Score:
        solution: Mapping[str, Any] = state.metadata["solution"]
        marking: Marking = mark_reply(state.output.completion, solution)
        explanation: str = (
            f"{marking.correct_cells} of {marking.total_cells} cells right"
            if marking.parsed
            else "no complete JSON object with a solution in the reply"
        )
        return Score(
            value=SOLVED_SCORE if marking.solved else UNSOLVED_SCORE,
            answer=None if marking.answer is None else json.dumps(marking.answer),
            explanation=explanation,
            metadata={
                "size": grid_size(solution),
                "correct_cells": marking.correct_cells,
                "total_cells": marking.total_cells,
                "parsed": marking.parsed,
            },
        )

    return score


# ── the Task ───────────────────────────────────────────────────────────────────────────────
@task
def zebralogic() -> Task:
    """ZebraLogic grid mode: 1,000 logic-grid puzzles in file order, one generate, cell match."""

    return Task(
        dataset=MemoryDataset(
            samples=[record_to_sample(row) for row in load_rows()], name="zebralogic"
        ),
        solver=generate(),
        scorer=zebralogic_grid_match(),
    )

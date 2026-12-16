# pyright: reportMissingImports=false
# WHY file-level: the local Task imports inspect_ai, absent in the extra-less typecheck install.
"""ZebraLogic as a LOCAL inspect Task (OME-2123): the authors' prompt and marking, exactly.

What these tests pin, and why:

- the copied code IS the authors': each vendored function, trailing whitespace stripped (the
  repo's hook empties whitespace-only lines), hashes to the authors' function at
  WildEval/ZeroEval@8c1485ed, and the restated prompt template to the authors' constant;
- the Candidate's prompt: for a stand-in puzzle it hashes to what the authors'
  ``apply_lgp_grid_template`` returns (computed once by running their file at the pin), and it
  never holds a value of the answer grid;
- the marking: every stand-in reply below scores as the authors' own ``eval_model`` scored it
  (each expectation was computed by running their unchanged function at the pin); the four
  replies their code crashes on score as the named deviation says;
- the run's summary: the authors' pooled cell accuracy and size buckets, on a worked example.

The full check, outside this suite: replaying ZeroEval's published replies for four models
(4,000 replies) through this Task gave the authors' per-puzzle marks and summary rows exactly.
It needs the gated answer grids, so it is in the PR, not here.

No network, no model: the dataset loader is replaced, and replies are fixed strings. Runs only
with the `inspect` extra installed.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.dataset import Sample  # noqa: E402
from inspect_ai.model import ModelOutput  # noqa: E402
from inspect_ai.scorer import SampleScore, Score, Target  # noqa: E402
from inspect_ai.solver import TaskState  # noqa: E402

from screamingface_engine.benchmarks.case_records import CANDIDATE_ABSTAINED  # noqa: E402
from screamingface_engine_inspect.local_tasks.zebralogic import zebralogic  # noqa: E402
from screamingface_engine_inspect.local_tasks.zebralogic.vendor import zeroeval  # noqa: E402
from screamingface_engine_inspect.local_tasks.zebralogic.zebralogic import (  # noqa: E402
    MISSING_FROM_CELL_ACCURACY,
    SIZE_BUCKETS,
    ZebraLogicRowError,
    load_rows,
    mark_reply,
    record_to_sample,
    zebralogic_grid_match,
    zebralogic_summary,
)
from screamingface_engine_inspect.scorer_metrics import zero_sample_score  # noqa: E402

_VENDORED: Path = Path(zeroeval.__file__)

#: sha256 of each copied function's source lines, each line right-stripped, joined by "\n",
#: computed from the authors' files at ZeroEval@8c1485ed with :func:`_function_digests`.
_AUTHORS_FUNCTION_SHA256: dict[str, str] = {
    "apply_lgp_grid_template": "94f14ec6f0f338676cf9dfcf17b2710ac0d798d601b79818d04e0a7f23464ed8",
    "extract_last_complete_json": (
        "63145f970852208cbdb71f6364d2a07996e66605408aea429311adb8bd7fe5ea"
    ),
    "clear_output": "fbb2652112f137554335b964fbba65e19d81de5c6da5de31b9e7f7ee1652c50b",
}
#: sha256 of the authors' ``ZEBRA_GRID`` constant (``src/templates/ZEBRA_GRID.py``).
_AUTHORS_TEMPLATE_SHA256: str = "dd4b8c12996ac0342e3ee2ad0e8737ab1e3043c4756a33721709ac92d60e570d"

#: A stand-in 2-house, 3-trait puzzle and its grid (the real grids are gated; none is kept here).
_PUZZLE: str = (
    "There are 2 houses, numbered 1 to 2 from left to right.\n\n## Clues:\n"
    "1. Arnold is in the first house."
)
_GRID: dict[str, Any] = {
    "header": ["House", "Name", "Drink", "Pet"],
    "rows": [["1", "Arnold", "tea", "cat"], ["2", "Peter", "water", "dog"]],
}
#: sha256 of the authors' ``apply_lgp_grid_template`` output for ``_PUZZLE`` and ``_GRID``.
_AUTHORS_PROMPT_SHA256: str = "c8e6bdde466524cba67c814784276f2b568705d1b5be42bbfc4fb0e36bde3966"


def _sha256(text: str) -> str:
    """The hex sha256 of a text's UTF-8 bytes."""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _function_digests(source: str) -> dict[str, str]:
    """Each top-level function's source lines, right-stripped and hashed — the same cut on the
    authors' file and on our copy."""

    lines: list[str] = source.splitlines()
    digests: dict[str, str] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef):
            assert node.end_lineno is not None
            block: list[str] = lines[node.lineno - 1 : node.end_lineno]
            digests[node.name] = _sha256("\n".join(line.rstrip() for line in block))
    return digests


def _row(**overrides: Any) -> dict[str, Any]:
    """A dataset row shaped like allenai/ZebraLogicBench-private's ``grid_mode``, stand-in text."""

    row: dict[str, Any] = {
        "id": "lgp-test-2x3-0",
        "size": "2*3",
        "puzzle": _PUZZLE,
        "solution": json.loads(json.dumps(_GRID)),
        "created_at": "2024-07-03T21:21:29.209499",
    }
    row.update(overrides)
    return row


# ── the copied code is the authors' ───────────────────────────────────────────────────────
@pytest.mark.parametrize("name", sorted(_AUTHORS_FUNCTION_SHA256))
def test_each_copied_function_is_the_authors_function(name: str) -> None:
    """INVARIANT: stripping trailing whitespace, our copy hashes to the authors' function."""

    ours: dict[str, str] = _function_digests(_VENDORED.read_text(encoding="utf-8"))

    assert ours[name] == _AUTHORS_FUNCTION_SHA256[name]


def test_the_copy_holds_no_function_beyond_the_pinned_ones() -> None:
    """A function added to the vendored file would grade unseen by the hash test above."""

    ours: dict[str, str] = _function_digests(_VENDORED.read_text(encoding="utf-8"))

    assert set(ours) == set(_AUTHORS_FUNCTION_SHA256)


def test_the_restated_template_is_the_authors_constant_byte_for_byte() -> None:
    """The template's two trailing spaces survive: the Candidate reads the authors' bytes."""

    assert _sha256(zeroeval.ZEBRA_GRID) == _AUTHORS_TEMPLATE_SHA256
    assert "# Example Puzzle \n" in zeroeval.ZEBRA_GRID
    assert "# Puzzle to Solve \n" in zeroeval.ZEBRA_GRID


def test_the_header_links_the_authors_files_at_the_pinned_commit() -> None:
    """A reader reaches the authors' exact lines in one click, never through a branch name."""

    docstring: str = ast.get_docstring(ast.parse(_VENDORED.read_text(encoding="utf-8"))) or ""
    blob: str = (
        "https://github.com/WildEval/ZeroEval/blob/8c1485edf12c6efb5f69135a562927c5ad484059/src/"
    )

    assert f"{blob}templates/ZEBRA_GRID.py" in docstring
    assert f"{blob}_TEMPLATES.py#L32-L43" in docstring
    assert f"{blob}evaluation/eval_utils.py#L111-L137" in docstring
    assert f"{blob}unified_utils.py#L110-L122" in docstring


# ── the Candidate's prompt ────────────────────────────────────────────────────────────────
def test_the_prompt_equals_the_authors_builder() -> None:
    """INVARIANT: the Candidate reads exactly what the authors' harness sends for the puzzle."""

    sample: Sample = record_to_sample(_row())

    assert isinstance(sample.input, str)
    assert _sha256(sample.input) == _AUTHORS_PROMPT_SHA256


def test_the_prompt_holds_the_empty_grid_and_no_answer() -> None:
    """The grid's trait names and house count shape the template; its values never appear,
    so the Case input carries no answer."""

    sample: Sample = record_to_sample(_row())
    assert isinstance(sample.input, str)

    # WHY: only the part after the marker is built from this Case. The authors' worked
    # example above it is fixed text with its own filled grid ("Arnold" lives in House 1).
    to_solve: str = sample.input.split("# Puzzle to Solve \n", 1)[1]
    assert _PUZZLE in to_solve
    assert '"House 2": {\n            "Name": "___",' in to_solve
    for cells in _GRID["rows"]:
        for value in cells[1:]:
            assert f'"{value}"' not in to_solve


def test_the_grid_is_kept_as_private_grading_material() -> None:
    """The scorer reads the grid from the metadata; the target holds the same grid as text."""

    sample: Sample = record_to_sample(_row())

    assert sample.id == "lgp-test-2x3-0"
    assert sample.metadata == {"size": "2*3", "solution": _GRID}
    assert json.loads(str(sample.target)) == _GRID


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"id": None}, "id must be"),
        ({"size": ""}, "size must be"),
        ({"puzzle": "  "}, "puzzle must be"),
        ({"solution": None}, "must be a grid"),
        ({"solution": {"header": ["Name", "House"], "rows": [["a", "1"]]}}, "first column"),
        ({"solution": {"header": ["House", "Name"], "rows": []}}, "no rows"),
        ({"solution": {"header": ["House", "Name"], "rows": [["1"]]}}, "2 text cells"),
        ({"size": "3*3"}, "disagrees with its grid, 2\\*3"),
    ],
)
def test_a_malformed_row_is_refused_by_name(overrides: dict[str, Any], message: str) -> None:
    """A row the authors' prompt builder or marker could not handle stops the build, named."""

    with pytest.raises(ZebraLogicRowError, match=message):
        record_to_sample(_row(**overrides))


def test_a_size_outside_the_authors_buckets_is_refused() -> None:
    """A 7*2 puzzle would fall in no bucket of the summary; it is refused at build, not run."""

    grid: dict[str, Any] = {
        "header": ["House", "Name", "Drink"],
        "rows": [[str(house), f"n{house}", f"d{house}"] for house in range(1, 8)],
    }

    with pytest.raises(ZebraLogicRowError, match="none of the authors' size buckets"):
        record_to_sample(_row(size="7*2", solution=grid))


def test_a_dataset_of_the_wrong_size_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A grown or shrunk dataset would ship a different Benchmark under the same name."""

    import datasets

    asked: list[tuple[Any, ...]] = []

    def fake_load_dataset(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        asked.append((*args, kwargs))
        return [_row()]

    monkeypatch.setattr(datasets, "load_dataset", fake_load_dataset)

    with pytest.raises(ZebraLogicRowError, match="holds 1 rows"):
        load_rows()
    assert asked == [
        (
            "allenai/ZebraLogicBench-private",
            "grid_mode",
            {"split": "test", "revision": zebralogic.DATASET_REVISION},
        )
    ]


def test_the_size_buckets_cover_the_25_sizes_once_each() -> None:
    """Every size 2*2 to 6*6 is in exactly one of the authors' four buckets."""

    every: list[str] = [size for sizes in SIZE_BUCKETS.values() for size in sizes]

    assert sorted(every) == sorted(f"{h}*{t}" for h in range(2, 7) for t in range(2, 7))
    assert [len(sizes) for sizes in SIZE_BUCKETS.values()] == [8, 7, 5, 5]


# ── the marking ───────────────────────────────────────────────────────────────────────────
def _answer(**changes: Any) -> dict[str, dict[str, Any]]:
    """The right answer grid, with "<house>__<trait>" cells changed."""

    grid: dict[str, dict[str, Any]] = {
        "House 1": {"Name": "Arnold", "Drink": "tea", "Pet": "cat"},
        "House 2": {"Name": "Peter", "Drink": "water", "Pet": "dog"},
    }
    for cell, value in changes.items():
        house, trait = cell.split("__")
        grid[f"House {house}"][trait] = value
    return grid


def _reply(answer: object) -> str:
    """A reply that reasons, then answers in the authors' JSON shape."""

    return "Let me think.\n" + json.dumps({"reasoning": "r", "solution": answer}, indent=4)


#: Stand-in replies → (cells right, cells, solved, parsed). Each expectation is what the authors'
#: unchanged ``eval_model`` (zebra_grid_eval.py at the pin) returned for that exact reply.
_AUTHORS_MARKS: dict[str, tuple[str, tuple[int, int, bool, bool]]] = {
    "all right": (_reply(_answer()), (6, 6, True, True)),
    "case and spaces ignored": (
        _reply(_answer(**{"1__Name": "  ARNOLD ", "2__Drink": "Water"})),
        (6, 6, True, True),
    ),
    "one cell wrong": (_reply(_answer(**{"2__Pet": "cat"})), (5, 6, False, True)),
    "a list cell reads its first item": (
        _reply(_answer(**{"1__Name": ["Arnold", "Peter"]})),
        (6, 6, True, True),
    ),
    "empty and null cells are wrong": (
        _reply(_answer(**{"1__Name": "", "2__Pet": None})),
        (4, 6, False, True),
    ),
    "a missing house is wrong": (
        _reply({"House 1": {"Name": "Arnold", "Drink": "tea", "Pet": "cat"}}),
        (3, 6, False, True),
    ),
    "no JSON is no answer": ("I could not solve it.", (0, 6, False, False)),
    "JSON without a solution is no answer": (
        '{"reasoning": "r", "answer": {}}',
        (0, 6, False, False),
    ),
    "a null solution is no answer": ('{"reasoning": "r", "solution": null}', (0, 6, False, False)),
    "only the last JSON object counts": (
        _reply(_answer())
        + "\nOn reflection:\n"
        + json.dumps({"solution": _answer(**{"1__Name": "Eric"})}),
        (5, 6, False, True),
    ),
    "a broken last object is no answer, even after a right one": (
        _reply(_answer()) + '\nAlso {"solution": {"House 1": }}',
        (0, 6, False, False),
    ),
    "a newline inside a JSON string is deleted, not fatal": (
        '{"reasoning": "line one\nline two", "solution": ' + json.dumps(_answer()) + "}",
        (6, 6, True, True),
    ),
}

#: The replies the authors' code CRASHES on (the error it raised, from running it at the pin),
#: and what the named deviation in ``mark_reply`` gives instead: those cells are wrong.
_DEVIATION_MARKS: dict[str, tuple[str, tuple[int, int, bool, bool]]] = {
    # TypeError: object of type 'int' has no len()
    "a number in a cell": (_reply(_answer(**{"1__Name": 3})), (5, 6, False, True)),
    # AttributeError: 'int' object has no attribute 'lower'
    "a list of a number": (_reply(_answer(**{"1__Name": [3]})), (5, 6, False, True)),
    # TypeError: string indices must be integers, not 'str'
    "a solution that is text": ('{"solution": "House 1 is Arnold"}', (0, 6, False, True)),
    # TypeError: string indices must be integers, not 'str'
    "a house that is text": (
        '{"solution": {"House 1": "Name: Arnold", "House 2": "x"}}',
        (0, 6, False, True),
    ),
}


@pytest.mark.parametrize("case", sorted(_AUTHORS_MARKS))
def test_a_reply_is_marked_as_the_authors_code_marks_it(case: str) -> None:
    """INVARIANT: for every reply the authors' code can mark, our marking is theirs."""

    reply, expected = _AUTHORS_MARKS[case]

    marking = mark_reply(reply, _GRID)

    assert (marking.correct_cells, marking.total_cells, marking.solved, marking.parsed) == expected


@pytest.mark.parametrize("case", sorted(_DEVIATION_MARKS))
def test_a_reply_the_authors_code_crashes_on_counts_those_cells_wrong(case: str) -> None:
    """The named deviation: a malformed cell is wrong, not a failed Case that would leave the
    run's denominator and lift the score."""

    reply, expected = _DEVIATION_MARKS[case]

    marking = mark_reply(reply, _GRID)

    assert (marking.correct_cells, marking.total_cells, marking.solved, marking.parsed) == expected


#: Replies carrying the special-token strings the authors' ``clear_output`` removes before their
#: marking ever sees a reply → (cells right, cells, solved, parsed) after that cleaning.
_CLEANED_MARKS: dict[str, tuple[str, tuple[int, int, bool, bool]]] = {
    "a marker inside a cell": (
        _reply(_answer(**{"1__Name": "Arnold<end_of_turn>"})),
        (6, 6, True, True),
    ),
    "a marker between JSON tokens": (
        _reply(_answer()).replace('"solution":', '"solution":<pad>'),
        (6, 6, True, True),
    ),
    "a marker inside a list cell": (
        _reply(_answer(**{"2__Name": ["Peter<|endoftext|>", "Eric"]})),
        (6, 6, True, True),
    ),
}


@pytest.mark.parametrize("case", sorted(_CLEANED_MARKS))
def test_the_authors_reply_cleaning_runs_before_marking(case: str) -> None:
    """Their harness saves every reply through ``clear_output``, so a marker that would break a
    cell or the JSON here never reached their marking; without the cleaning these replies score
    lower than the authors would score them."""

    reply, expected = _CLEANED_MARKS[case]

    marking = mark_reply(reply, _GRID)

    assert (marking.correct_cells, marking.total_cells, marking.solved, marking.parsed) == expected


def test_a_reasoning_that_is_not_text_is_ignored_and_the_grid_is_marked() -> None:
    """The authors' code crashes on a null reasoning (``len(None)``) before it marks a cell. The
    grid is what is graded, so a right grid with a null reasoning is solved here, as the named
    deviation says, not counted wrong like the cell and grid shapes above."""

    reply: str = json.dumps({"reasoning": None, "solution": _answer()})

    marking = mark_reply(reply, _GRID)

    assert (marking.correct_cells, marking.total_cells, marking.solved, marking.parsed) == (
        6,
        6,
        True,
        True,
    )


def _score(reply: str, metadata: dict[str, Any] | None = None) -> Score:
    """Run the scorer on one reply against the stand-in Case's metadata."""

    state = TaskState(
        model="mockllm/model",  # type: ignore[arg-type]
        sample_id="lgp-test-2x3-0",
        epoch=1,
        input="unused",
        messages=[],
        output=ModelOutput.from_content("mockllm/model", reply),
        metadata={"size": "2*3", "solution": _GRID} if metadata is None else metadata,
    )
    score: Score | None = asyncio.run(zebralogic_grid_match()(state, Target(json.dumps(_GRID))))
    assert score is not None
    return score


def test_the_scorer_scores_a_solved_puzzle_1_and_files_its_cells(no_network: None) -> None:
    """Graded offline, as in a run pod; the metadata carries what the summary pools."""

    score: Score = _score(_reply(_answer()))

    assert score.value == 1.0
    assert score.metadata == {"size": "2*3", "correct_cells": 6, "total_cells": 6, "parsed": True}
    assert score.explanation == "6 of 6 cells right"


def test_the_scorer_scores_a_partial_grid_0_and_never_shows_the_key(no_network: None) -> None:
    """A partial grid is unsolved; the explanation counts cells and names none of the key's
    values, so a Report never shows the answer."""

    score: Score = _score(_reply(_answer(**{"2__Pet": "fish"})))

    assert score.value == 0.0
    assert score.explanation == "5 of 6 cells right"
    assert json.loads(str(score.answer))["House 2"]["Pet"] == "fish"
    assert "dog" not in str(score.explanation)


def test_the_scorer_says_when_a_reply_held_no_answer(no_network: None) -> None:
    """The Report shows why a reply scored 0 when it never gave a grid."""

    score: Score = _score("I could not solve it.")

    assert score.value == 0.0
    assert score.answer is None
    assert score.explanation == "no complete JSON object with a solution in the reply"
    assert score.metadata is not None and score.metadata["parsed"] is False


def test_the_scorer_refuses_a_case_with_no_grid() -> None:
    """Grading against a guessed grid would be a wrong score with no failure anywhere."""

    with pytest.raises(KeyError, match="solution"):
        _score(_reply(_answer()), metadata={"size": "2*3"})


# ── the run's summary ─────────────────────────────────────────────────────────────────────
def _summary(scores: list[SampleScore]) -> dict[str, float]:
    """The run's summary over ``scores``. WHY ``Any``: inspect's ``Metric`` alias types its
    argument as ``list[Score]``, though the Engine hands it ``SampleScore``s."""

    compute: Any = zebralogic_summary()
    return compute(scores)


def _filed(size: str, right: int, total: int, *, parsed: bool = True, **extra: Any) -> SampleScore:
    """A graded Case as the scorer files it."""

    metadata: dict[str, Any] = {
        "size": size,
        "correct_cells": right,
        "total_cells": total,
        "parsed": parsed,
        **extra,
    }
    return SampleScore(score=Score(value=1.0 if right == total else 0.0, metadata=metadata))


def test_the_summary_pools_cells_and_splits_sizes_as_the_authors_do() -> None:
    """The metric docstring's worked example, every key of the authors' summary row; the
    pooling itself is pinned by the next test, whose numbers tell pooled from averaged."""

    summary: dict[str, float] = _summary(
        [
            _filed("2*3", 6, 6),
            _filed("2*3", 5, 6),
            _filed("3*4", 0, 12, parsed=False),
            _filed("4*5", 10, 20),
            _filed("5*5", 25, 25),
        ]
    )

    assert summary == pytest.approx(
        {
            "puzzle_accuracy": 0.4,
            "cell_accuracy": 46 / 69,
            "no_answer_rate": 0.2,
            "puzzles_missing_from_cell_accuracy": 0.0,
            "small_puzzle_accuracy": 0.5,
            "medium_puzzle_accuracy": 0.0,
            "large_puzzle_accuracy": 0.0,
            "xl_puzzle_accuracy": 1.0,
        }
    )


def test_cell_accuracy_weighs_a_big_grid_by_its_cells() -> None:
    """A solved 2*2 (4 cells) and a 6*6 with none right (36 cells): pooled 4/40 = 0.1, where a
    mean of the two puzzles' shares would say 0.5."""

    summary: dict[str, float] = _summary([_filed("2*2", 4, 4), _filed("6*6", 0, 36)])

    assert summary["cell_accuracy"] == pytest.approx(0.1)


def test_a_bucket_with_no_puzzle_in_the_run_is_left_out() -> None:
    """A run of small puzzles only publishes no 0.0 for the other three buckets."""

    summary: dict[str, float] = _summary([_filed("2*2", 4, 4)])

    assert set(summary) == {
        "puzzle_accuracy",
        "cell_accuracy",
        "no_answer_rate",
        "puzzles_missing_from_cell_accuracy",
        "small_puzzle_accuracy",
    }


def test_an_abstained_case_is_no_answer_with_no_cell_right() -> None:
    """The Engine zeroes an abstained Case's value and keeps its metadata; the summary must not
    credit the kept cell count."""

    abstained: SampleScore = SampleScore(
        score=Score(
            value=0.0,
            metadata={
                "size": "2*2",
                "correct_cells": 3,
                "total_cells": 4,
                "parsed": True,
                CANDIDATE_ABSTAINED: True,
            },
        )
    )

    summary: dict[str, float] = _summary([abstained, _filed("2*2", 4, 4)])

    assert summary["cell_accuracy"] == pytest.approx(4 / 8)
    assert summary["no_answer_rate"] == pytest.approx(0.5)


def test_a_bare_abstained_case_is_an_unsolved_puzzle_missing_from_cell_accuracy() -> None:
    """The Engine hands a Case whose Score was never filed to the metric as the bare abstain
    mark (``zero_sample_score(None, n)``): no size, no cells. The run must still summarise, the
    puzzle counts unsolved and unanswered, and the Report says one puzzle is missing from cell
    accuracy rather than leaving the smaller denominator unexplained. The docstring's example."""

    summary: dict[str, float] = _summary(
        [
            _filed("2*3", 6, 6),
            _filed("2*3", 5, 6),
            _filed("3*4", 0, 12, parsed=False),
            _filed("4*5", 10, 20),
            _filed("5*5", 25, 25),
            zero_sample_score(None, 6),
        ]
    )

    assert summary == pytest.approx(
        {
            "puzzle_accuracy": 2 / 6,
            "cell_accuracy": 46 / 69,
            "no_answer_rate": 2 / 6,
            MISSING_FROM_CELL_ACCURACY: 1.0,
            "small_puzzle_accuracy": 0.5,
            "medium_puzzle_accuracy": 0.0,
            "large_puzzle_accuracy": 0.0,
            "xl_puzzle_accuracy": 1.0,
        }
    )


def test_a_score_without_its_cell_count_fails_the_summary_loudly() -> None:
    """A puzzle missing from the cell total would move cell accuracy silently."""

    with pytest.raises(KeyError):
        _summary([SampleScore(score=Score(value=0.0))])

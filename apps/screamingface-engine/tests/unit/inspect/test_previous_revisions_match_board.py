# pyright: reportMissingImports=false
# WHY file-level: this suite imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""Every Benchmark's previous revisions match the live leaderboard's own list (OME-2001).

FEATURE: revision notes. A note may only sit on the current id or a previous id
(`Benchmark._validate_revision_history`), so the previous ids are what make "a note on a wrong
or non-existent id" impossible. The owner's rule (2026-12-02): take them from the leaderboard,
not from code comments, because comments also name ids that were moved before anyone ran them
and never reached the board (GSM8K's 075954bfd63059e0, MuSiQue's 1ae798e073477a54).

The source of truth is the newest `tests/fixtures/board_revisions_<date>.json`, written by
`scripts/board_revisions_snapshot.py` (one read-only GET per Benchmark on
https://leaderboard.screamingface.ai; the first was taken 2 Dec 2026). CI never calls
production, so this proves the code matches that copy, not today's board.

INVARIANT: for every Benchmark, `previous_revisions` == the snapshot's ids minus the current
`revision`. That still holds after ONE later move (the old current id is already in the
snapshot and must join `previous_revisions`); a second move, or a move of a Benchmark newer
than the snapshot, needs a fresh snapshot.

Runs only with the `inspect` extra installed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")
pytest.importorskip("inspect_evals")

from screamingface_engine.benchmarks import Benchmark  # noqa: E402
from screamingface_engine.benchmarks.medxpert.definition import MEDXPERT  # noqa: E402
from screamingface_engine_inspect.benchmarks import BENCHMARKS, imported_benchmark  # noqa: E402

#: The newest board snapshot: ``scripts/board_revisions_snapshot.py`` writes a new dated file
#: beside the old ones, and the ISO date in the name sorts newest last.
_SNAPSHOT: Path = sorted((Path(__file__).parents[2] / "fixtures").glob("board_revisions_*.json"))[
    -1
]
#: Board ids the Engine no longer registers, each → the id that replaced it. Both became local
#: Tasks with a new catalogue id (see their local_tasks READMEs); the board keeps the old row
#: and its results, which belong to a different Benchmark id, so they are not previous
#: revisions of the new one.
_RENAMED: dict[str, str] = {
    "inspect-stereoset": "stereoset",
    "inspect-worldsense": "worldsense",
}


def _board() -> dict[str, set[str]]:
    """Each Benchmark id the board listed → every revision id it listed, current included."""

    raw: dict[str, dict[str, Any]] = json.loads(_SNAPSHOT.read_text())["benchmarks"]
    return {
        benchmark_id: {str(entry["current"]), *(str(p) for p in entry["previous"])}
        for benchmark_id, entry in raw.items()
    }


def _engine() -> dict[str, Benchmark]:
    """Every Benchmark the Engine registers, by id: the imported rows plus MedXpertQA."""

    benchmarks: list[Benchmark] = [imported_benchmark(spec.key).benchmark for spec in BENCHMARKS]
    benchmarks.append(MEDXPERT)
    return {benchmark.id: benchmark for benchmark in benchmarks}


def test_every_benchmark_the_board_lists_is_registered_in_the_engine() -> None:
    """WHY: a snapshot entry with no Engine Benchmark would make the rule below vacuous for it,
    e.g. a renamed id whose history then silently drops."""

    engine: dict[str, Benchmark] = _engine()
    missing: set[str] = set(_board()) - set(engine)

    assert missing == set(_RENAMED), f"unexplained board ids: {sorted(missing - set(_RENAMED))}"
    assert set(_RENAMED.values()) <= set(engine)


def test_previous_revisions_equal_the_boards_ids_minus_the_current_one() -> None:
    board: dict[str, set[str]] = _board()
    wrong: dict[str, tuple[list[str], list[str]]] = {}
    for benchmark_id, benchmark in _engine().items():
        # A Benchmark the board does not list (unlisted, private, or newer than the snapshot)
        # has no public history, so it declares none.
        expected: set[str] = board.get(benchmark_id, {benchmark.revision}) - {benchmark.revision}
        if set(benchmark.previous_revisions) != expected:
            wrong[benchmark_id] = (sorted(benchmark.previous_revisions), sorted(expected))

    assert not wrong, f"previous_revisions (code, board) disagree: {wrong}"


def test_every_benchmark_with_a_previous_revision_notes_its_current_one() -> None:
    """A moved revision says why it moved (owner decision, 2026-12-02, on review of #2218).

    WHY: notes stay optional on a Benchmark that never moved, but a reader who sees a Previous
    entry in the dropdown must be able to read what changed. Forgetting the note on a move is
    the mistake this catches, e.g. FrontierScience's 826050de44778515 without its line.
    """

    unnoted: list[str] = sorted(
        benchmark_id
        for benchmark_id, benchmark in _engine().items()
        if benchmark.previous_revisions
        and benchmark.revision not in {revision for revision, _note in benchmark.revision_notes}
    )

    assert not unnoted, f"moved Benchmarks with no note on their current revision: {unnoted}"


def test_mmlu_pro_lists_its_one_previous_revision_and_notes_its_current_one() -> None:
    """The worked example from the ticket: 145edec84bfc2324 → 4efebd6cc74c2dca on 25 Nov."""

    entry: dict[str, object] = imported_benchmark("mmlu_pro").benchmark.catalog_entry()

    assert imported_benchmark("mmlu_pro").benchmark.previous_revisions == ("145edec84bfc2324",)
    assert entry["revision_notes"] == {
        "4efebd6cc74c2dca": (
            "Wrapped answer letters such as ANSWER: $B$ now read as B. Old results can be "
            "re-graded onto this revision."
        )
    }


@pytest.mark.parametrize("key", ["cyse4_threat_intelligence", "mmmu_multiple_choice", "mathvista"])
def test_a_row_whose_old_id_spans_the_case_change_does_not_promise_a_regrade(key: str) -> None:
    """These 3 of the wrapped-letter rows moved from an id that also spans OME-1853's Case
    change (held 2026-11-09): an entry from before it is refused (`regrade_incomplete`) and needs
    a fresh run. WHY: the other 41 rows' note says old results can be re-graded, which a reader
    of these 3 boards would wrongly take to cover every old result."""

    benchmark: Benchmark = imported_benchmark(key).benchmark
    note: str = dict(benchmark.revision_notes)[benchmark.revision]

    assert note.endswith("Results from before 9 Nov need a fresh run.")
    assert "re-graded" not in note

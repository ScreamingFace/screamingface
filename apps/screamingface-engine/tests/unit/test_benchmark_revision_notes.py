"""A Benchmark's previous revisions and its revision notes (OME-2001, PR 1).

FEATURE: revision notes. A reader who switches a leaderboard's revision dropdown should be able
to read, per revision, what changed. The Engine is where that text is written, beside the id.

INVARIANT: a note can only sit on a real revision of its Benchmark: the current `revision` or
one of `previous_revisions`. A note on any other id is refused when the Benchmark is built, so a
typo'd id can never ship a note that silently attaches to nothing. `previous_revisions` itself is
pinned to the live leaderboard by `tests/unit/inspect/test_previous_revisions_match_board.py`.

These tests build a stand-in Benchmark, so they need no `inspect` extra.
"""

from __future__ import annotations

from typing import Any

import pytest

from screamingface_engine.benchmarks import Benchmark, BenchmarkDeclaration
from url4 import Node, text

_CURRENT: str = "4efebd6cc74c2dca"
_PREVIOUS: str = "145edec84bfc2324"
#: A real-looking note: MMLU-Pro's own, 112 characters.
_NOTE: str = (
    "Wrapped answer letters such as ANSWER: $B$ now read as B. Old results can be re-graded "
    "onto this revision."
)


def _build(_selected: object) -> Node:
    """A protocol the tests never run; only construction is under test."""

    return text("unused")


def _benchmark(
    *,
    previous_revisions: tuple[str, ...] = (),
    revision_notes: tuple[tuple[str, str], ...] = (),
    revision: str = _CURRENT,
) -> Benchmark:
    """A stand-in Benchmark carrying only the two fields under test."""

    return Benchmark(
        id="example-notes",
        title="Example Notes",
        description="A stand-in for revision-note construction checks.",
        revision=revision,
        case_count=1,
        build=_build,
        declaration=BenchmarkDeclaration(
            failure_policy="coverage_declare", interaction="single_shot", difficulty="easy"
        ),
        previous_revisions=previous_revisions,
        revision_notes=revision_notes,
    )


def test_a_benchmark_declares_neither_field_by_default_and_serves_an_empty_object() -> None:
    """WHY always served: like `regradable_from`, an empty object means "no notes", so no
    reader needs an absent-key branch."""

    benchmark: Benchmark = _benchmark()

    assert benchmark.previous_revisions == ()
    assert benchmark.revision_notes == ()
    assert benchmark.catalog_entry()["revision_notes"] == {}


def test_notes_on_the_current_and_a_previous_revision_are_served_keyed_by_id() -> None:
    benchmark: Benchmark = _benchmark(
        previous_revisions=(_PREVIOUS,),
        revision_notes=((_CURRENT, _NOTE), (_PREVIOUS, "First note.")),
    )

    assert benchmark.catalog_entry()["revision_notes"] == {
        _CURRENT: _NOTE,
        _PREVIOUS: "First note.",
    }


def test_a_stand_in_revision_that_is_not_hex_may_still_carry_a_note() -> None:
    """The key is checked by membership, not by format: the current id is whatever the
    Benchmark publishes, and test stand-ins publish ids such as `example-smoke-v1`."""

    benchmark: Benchmark = _benchmark(
        revision="example-smoke-v1", revision_notes=(("example-smoke-v1", "A note."),)
    )

    assert benchmark.catalog_entry()["revision_notes"] == {"example-smoke-v1": "A note."}


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("0123456789abcdef", id="a real-looking id this Benchmark never published"),
        pytest.param("145edec84bfc2325", id="one character off a previous id"),
        pytest.param("4EFEBD6CC74C2DCA", id="the current id in capitals"),
    ],
)
def test_a_note_on_an_id_that_is_not_one_of_this_benchmarks_revisions_is_refused(
    key: str,
) -> None:
    """The owner's rule: no note on a wrong or non-existent id (OME-2001, 2026-12-02)."""

    with pytest.raises(ValueError, match="not one of its revisions"):
        _benchmark(previous_revisions=(_PREVIOUS,), revision_notes=((key, _NOTE),))


def test_two_notes_on_the_same_id_are_refused() -> None:
    """WHY: the catalogue serves an object keyed by id, so the second note would silently win."""

    with pytest.raises(ValueError, match="more than one note"):
        _benchmark(revision_notes=((_CURRENT, _NOTE), (_CURRENT, "Another.")))


@pytest.mark.parametrize(
    "note",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="blank"),
        pytest.param("Grading changed.\nNot comparable.", id="two lines"),
        pytest.param("Grading changed.\tNot comparable.", id="a tab"),
        pytest.param(" Grading changed.", id="leading space"),
        pytest.param("Grading changed. ", id="trailing space"),
        pytest.param(None, id="not text"),
    ],
)
def test_a_note_that_is_not_one_clean_line_of_text_is_refused(note: Any) -> None:
    """WHY `Any`: one case passes `None` on purpose, a value the field's type forbids."""

    with pytest.raises(ValueError, match="one line of plain text"):
        _benchmark(revision_notes=((_CURRENT, note),))


def test_a_note_of_120_characters_is_kept_and_121_is_refused() -> None:
    """The owner's "very short" as a hard limit (2026-12-02): 120 characters, the same cap as
    `focus`, so a note fits one line under the dropdown."""

    longest: str = "x" * 120

    assert _benchmark(revision_notes=((_CURRENT, longest),)).revision_notes == (
        (_CURRENT, longest),
    )
    with pytest.raises(ValueError, match="at most 120 characters"):
        _benchmark(revision_notes=((_CURRENT, longest + "x"),))


@pytest.mark.parametrize(
    ("previous", "match"),
    [
        pytest.param((_CURRENT,), "the current revision", id="the current id listed as previous"),
        pytest.param((_PREVIOUS, _PREVIOUS), "more than once", id="a duplicate"),
        pytest.param(("145edec84bfc232",), "16 lowercase hex", id="15 characters"),
        pytest.param(("145edec84bfc23245",), "16 lowercase hex", id="17 characters"),
        pytest.param(("145EDEC84BFC2324",), "16 lowercase hex", id="capitals"),
        pytest.param(("145edec84bfc232g",), "16 lowercase hex", id="not hex"),
    ],
)
def test_a_malformed_previous_revisions_list_is_refused(
    previous: tuple[str, ...], match: str
) -> None:
    """WHY a format rule here and not on note keys: a previous id is copied by hand from the
    board, and every id the board publishes is 16 lowercase hex characters."""

    with pytest.raises(ValueError, match=match):
        _benchmark(previous_revisions=previous)


def test_a_benchmark_with_a_previous_revision_and_no_note_on_its_current_one_is_refused() -> None:
    """The owner's rule (2026-12-02), held by the Engine, not only by the catalogue test.

    WHY here: `test_previous_revisions_match_board.py` checks only the catalogue rows and
    MedXpertQA, so a Benchmark built anywhere else (another plugin, a second hand-built one)
    could list a previous id the dropdown shows with no line saying what changed.
    """

    with pytest.raises(ValueError, match="needs a revision note"):
        _benchmark(previous_revisions=(_PREVIOUS,), revision_notes=((_PREVIOUS, "First note."),))

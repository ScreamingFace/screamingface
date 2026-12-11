"""The Benchmark Overview: a description's facts as a summary, facts and sections (OME-2159).

FEATURE: Benchmark Overview. The leaderboard page printed a Benchmark's whole description as one
paragraph (EnigmaEval's is about 2,500 characters). The overview carries the same facts as
separate values so the page can show one sentence and a fold per topic.

INVARIANT: the overview is served only when a Benchmark declares one, beside an unchanged
`description`, so every other Benchmark's catalogue entry stays byte-identical.
INVARIANT: text that would overflow the page is refused where it is written, at construction,
because an author here never opens the leaderboard to see it.

These tests build a stand-in Benchmark, so they need no `inspect` extra.
"""

from __future__ import annotations

import pytest

from screamingface_engine.benchmarks import Benchmark, BenchmarkDeclaration
from screamingface_engine.benchmarks.overview import (
    ANSWER_SENTENCE_LIMIT,
    CAVEAT_LIMIT,
    EXAMPLE_REPLY_LIMIT,
    FACT_VALUE_LIMIT,
    MAX_EXAMPLE_REPLIES,
    MAX_FACTS,
    MAX_POINTS,
    MAX_SECTIONS,
    POINT_LIMIT,
    SUMMARY_LIMIT,
    BenchmarkOverview,
    OverviewAnswerFormat,
)
from url4 import Node, text

_SUMMARY: str = "Two puzzles with no stated instructions, graded by exact match."
_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("What it tests", ("Long puzzles.", "Some come with pictures.")),
    ("How it is scored", ("The authors' own code grades it.",)),
)


def _build(_selected: object) -> Node:
    """A protocol the tests never run; only construction is under test."""

    return text("unused")


def _benchmark(overview: BenchmarkOverview | None = None) -> Benchmark:
    """A stand-in Benchmark carrying only the field under test."""

    return Benchmark(
        id="example-overview",
        title="Example Overview",
        description="A stand-in paragraph the overview must leave alone.",
        revision="4efebd6cc74c2dca",
        case_count=2,
        build=_build,
        declaration=BenchmarkDeclaration(
            failure_policy="coverage_declare", interaction="single_shot", difficulty="easy"
        ),
        overview=overview,
    )


def test_a_benchmark_without_an_overview_serves_no_overview_key() -> None:
    """WHY absent, not null: about a hundred Benchmarks declare none, and their catalogue
    entries must not change because two others gained one."""

    entry: dict[str, object] = _benchmark().catalog_entry()

    assert "overview" not in entry


def test_an_overview_is_served_beside_an_unchanged_description() -> None:
    overview: BenchmarkOverview = BenchmarkOverview(summary=_SUMMARY, sections=_SECTIONS)

    entry: dict[str, object] = _benchmark(overview).catalog_entry()

    assert entry["description"] == "A stand-in paragraph the overview must leave alone."
    assert entry["overview"] == {
        "summary": _SUMMARY,
        "sections": [
            {"title": "What it tests", "points": ["Long puzzles.", "Some come with pictures."]},
            {"title": "How it is scored", "points": ["The authors' own code grades it."]},
        ],
    }


def test_the_detail_resource_serves_the_same_overview_as_the_catalogue_entry() -> None:
    """WHY: the SDK reads one Benchmark by id and the leaderboard seed reads the listing; a
    reader of either must see the same overview."""

    benchmark: Benchmark = _benchmark(BenchmarkOverview(summary=_SUMMARY, sections=_SECTIONS))

    assert benchmark.resource()["overview"] == benchmark.catalog_entry()["overview"]


def test_optional_parts_are_served_only_when_set() -> None:
    """WHY present-only: the page checks for a key, never for an empty value, so an unset
    caveat can never render as an empty callout."""

    overview: BenchmarkOverview = BenchmarkOverview(
        summary=_SUMMARY,
        sections=_SECTIONS,
        caveat="Not comparable to the paper.",
        facts=(("Graded by", "code, exact match"),),
        canary="example:canary:1234",
        answer_format=OverviewAnswerFormat(
            sentence="Answer format: end with the answer in tags.",
            accepted=("<answer>sun</answer>",),
            rejected=("SUN",),
        ),
    )

    block: dict[str, object] = overview.as_block()

    assert block["caveat"] == "Not comparable to the paper."
    assert block["facts"] == [{"label": "Graded by", "value": "code, exact match"}]
    assert block["canary"] == "example:canary:1234"
    assert block["answer_format"] == {
        "sentence": "Answer format: end with the answer in tags.",
        "accepted": ["<answer>sun</answer>"],
        "rejected": ["SUN"],
    }
    assert set(BenchmarkOverview(summary=_SUMMARY, sections=_SECTIONS).as_block()) == {
        "summary",
        "sections",
    }


def test_a_judge_graded_answer_format_serves_its_sentence_with_no_example_replies() -> None:
    """WHY empty lists are allowed: grading a quoted reply for a judge-graded Benchmark would
    be a paid judge call, so its answer format claims no examples."""

    answer_format: OverviewAnswerFormat = OverviewAnswerFormat(sentence="No fixed format.")

    assert answer_format.as_block() == {
        "sentence": "No fixed format.",
        "accepted": [],
        "rejected": [],
    }


def test_an_answer_format_is_bounded_like_every_other_part() -> None:
    """WHY bound a derived part: it is drawn on the same page and stored in the same copy as the
    hand-written parts, so an answer format that grows long examples must fail where it is
    declared, not overflow a fold."""

    OverviewAnswerFormat(
        sentence="x" * ANSWER_SENTENCE_LIMIT,
        accepted=tuple("x" * EXAMPLE_REPLY_LIMIT for _ in range(MAX_EXAMPLE_REPLIES)),
    )
    with pytest.raises(ValueError, match="sentence must be at most"):
        OverviewAnswerFormat(sentence="x" * (ANSWER_SENTENCE_LIMIT + 1))
    with pytest.raises(ValueError, match="rejected must be at most"):
        OverviewAnswerFormat(
            sentence="End with the answer.",
            rejected=tuple("no" for _ in range(MAX_EXAMPLE_REPLIES + 1)),
        )
    with pytest.raises(ValueError, match="accepted reply must be at most"):
        OverviewAnswerFormat(
            sentence="End with the answer.", accepted=("x" * (EXAMPLE_REPLY_LIMIT + 1),)
        )
    with pytest.raises(ValueError, match="accepted reply must be non-empty"):
        OverviewAnswerFormat(sentence="End with the answer.", accepted=("",))


def test_the_summary_is_held_to_one_short_sentence() -> None:
    """WHY a hard limit: the summary is the one line every reader sees; a summary that grows
    back into a paragraph is the bug this feature removes."""

    BenchmarkOverview(summary="x" * SUMMARY_LIMIT, sections=_SECTIONS)
    with pytest.raises(ValueError, match="summary must be at most"):
        BenchmarkOverview(summary="x" * (SUMMARY_LIMIT + 1), sections=_SECTIONS)
    with pytest.raises(ValueError, match="summary must be non-empty"):
        BenchmarkOverview(summary="   ", sections=_SECTIONS)


def test_an_overview_needs_at_least_one_section_and_at_most_the_page_holds() -> None:
    with pytest.raises(ValueError, match="sections"):
        BenchmarkOverview(summary=_SUMMARY, sections=())
    too_many: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
        (f"Section {index}", ("A point.",)) for index in range(MAX_SECTIONS + 1)
    )
    with pytest.raises(ValueError, match="sections"):
        BenchmarkOverview(summary=_SUMMARY, sections=too_many)


def test_two_sections_cannot_share_a_title() -> None:
    """WHY: the page shows one fold per title; two folds with one name leave a reader unable
    to tell which holds what."""

    with pytest.raises(ValueError, match="repeated"):
        BenchmarkOverview(
            summary=_SUMMARY,
            sections=(("Licences", ("One.",)), ("Licences", ("Two.",))),
        )


def test_a_section_is_a_few_short_points_not_a_second_paragraph() -> None:
    with pytest.raises(ValueError, match="points"):
        BenchmarkOverview(summary=_SUMMARY, sections=(("Empty", ()),))
    with pytest.raises(ValueError, match="points"):
        BenchmarkOverview(
            summary=_SUMMARY, sections=(("Long", tuple("A point." for _ in range(MAX_POINTS + 1))),)
        )
    with pytest.raises(ValueError, match="point must be at most"):
        BenchmarkOverview(summary=_SUMMARY, sections=(("Long", ("x" * (POINT_LIMIT + 1),)),))


def test_facts_are_a_short_strip_of_short_values() -> None:
    too_many: tuple[tuple[str, str], ...] = tuple(
        (f"Fact {index}", "value") for index in range(MAX_FACTS + 1)
    )
    with pytest.raises(ValueError, match="facts"):
        BenchmarkOverview(summary=_SUMMARY, sections=_SECTIONS, facts=too_many)
    with pytest.raises(ValueError, match="fact value must be at most"):
        BenchmarkOverview(
            summary=_SUMMARY,
            sections=_SECTIONS,
            facts=(("Graded by", "x" * (FACT_VALUE_LIMIT + 1)),),
        )


def test_a_caveat_is_one_line() -> None:
    with pytest.raises(ValueError, match="caveat must be at most"):
        BenchmarkOverview(summary=_SUMMARY, sections=_SECTIONS, caveat="x" * (CAVEAT_LIMIT + 1))


def test_a_benchmark_refuses_an_overview_that_is_not_the_checked_type() -> None:
    """WHY: a plain dict would skip every limit above and reach the page unchecked."""

    with pytest.raises(ValueError, match="BenchmarkOverview"):
        _benchmark({"summary": _SUMMARY})  # type: ignore[arg-type]


def test_nul_in_authored_overview_text_is_rejected_before_publication() -> None:
    with pytest.raises(ValueError, match="NUL"):
        BenchmarkOverview(summary="One\x00sentence", sections=_SECTIONS)

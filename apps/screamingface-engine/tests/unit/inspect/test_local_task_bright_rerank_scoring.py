"""BRIGHT reranking's two pure steps: read a ranking out of a reply, score it by nDCG@10.

FEATURE: BRIGHT reranking Benchmark (`docs/spec/2026-11-20-bright-rerank-task.md`).
STORY: as a researcher comparing rerankers, I get the number the paper's scorer would give for
the same order, and a reply that ranked nothing is never credited with the retriever's order.

INVARIANT under test: `ndcg_at_10` equals `pytrec_eval`'s `ndcg_cut_10` (the function BRIGHT's
`calculate_retrieval_metrics` calls). Every expected value below is a `pytrec_eval` 0.5 output
for that ranking, computed on 2026-11-20, not a hand sum; `pytrec_eval` is a C extension and is
deliberately not an Engine dependency.
"""

from __future__ import annotations

import pytest

from screamingface_engine_inspect.local_tasks.bright_rerank.scoring import (
    ndcg_at_10,
    parse_ranking,
)


def _fenced(body: str) -> str:
    return f"```json\n{body}\n```"


# ── ndcg_at_10 ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("ranked", "gold", "expected"),
    [
        pytest.param(["a", "b", "c"], ["a", "b", "c"], 1.0, id="perfect"),
        pytest.param(["x", "y", "a"], ["a"], 0.5, id="gold-at-rank-3"),
        pytest.param(["a", "x", "b", "y"], ["a", "b", "c"], 0.7039180890341347, id="partial"),
        # WHY this case: "z" is gold but BM25 never retrieved it. It still counts in the ideal
        # DCG, so the best possible order of these candidates scores below 1.0.
        pytest.param(["x", "a"], ["a", "z"], 0.38685280723454163, id="gold-outside-candidates"),
        pytest.param(["x", "y"], ["a"], 0.0, id="none-found"),
        pytest.param([], ["a"], 0.0, id="empty-ranking"),
        pytest.param([f"x{i}" for i in range(10)] + ["a"], ["a"], 0.0, id="gold-at-rank-11"),
        pytest.param(
            [f"x{i}" for i in range(9)] + ["a"], ["a"], 0.2890648263178879, id="gold-at-rank-10"
        ),
        # Twelve gold ids: the ideal DCG is cut at ten too, so ten hits is a perfect score.
        pytest.param(
            [f"g{i}" for i in range(12)], [f"g{i}" for i in range(12)], 1.0, id="twelve-gold"
        ),
    ],
)
def test_ndcg_at_10_matches_pytrec_eval(
    ranked: list[str], gold: list[str], expected: float
) -> None:
    assert ndcg_at_10(ranked, gold) == pytest.approx(expected, abs=1e-12)


def test_ndcg_at_10_refuses_a_question_with_no_gold_documents() -> None:
    # INVARIANT: every BRIGHT question has at least one gold id; none means a broken Case, and
    # a default here would be a score nobody earned.
    with pytest.raises(ValueError, match="no gold"):
        ndcg_at_10(["a"], [])


# ── parse_ranking ───────────────────────────────────────────────────────────────────────────
def test_reads_a_fenced_json_list() -> None:
    assert parse_ranking(_fenced("[3, 1, 2]"), candidates=3) == [3, 1, 2]


def test_reads_the_list_after_step_by_step_reasoning() -> None:
    reply = "The essential problem is X.\n[2] is relevant because...\n\n" + _fenced("[2, 1]")
    assert parse_ranking(reply, candidates=3) == [2, 1]


def test_takes_the_last_fenced_list_when_the_reply_has_two() -> None:
    reply = _fenced("[1, 2]") + "\nOn reflection:\n" + _fenced("[2, 1]")
    assert parse_ranking(reply, candidates=2) == [2, 1]


def test_a_last_fence_that_is_not_a_list_is_no_ranking() -> None:
    # WHY (PR #2177 review, requester's decision 2026-12-07, for the owner to confirm): only
    # the LAST fenced block is the answer. Walking back to an earlier list graded an order
    # the Candidate had replaced. This test asserted the opposite until then, as
    # test_skips_a_later_fence_that_is_not_a_list.
    reply = _fenced("[2, 1]") + "\n" + _fenced('{"note": "done"}')
    assert parse_ranking(reply, candidates=2) is None


def test_a_withdrawn_list_is_never_graded() -> None:
    # The reviewer's example: a first list, a correction, and a final answer in the wrong shape.
    reply = _fenced("[3, 1, 2]") + "\nCorrected:\n" + _fenced('{"ranking": [2, 1, 3]}')
    assert parse_ranking(reply, candidates=3) is None


def test_a_broken_last_fence_does_not_fall_back_to_an_earlier_list() -> None:
    reply = _fenced("[2, 1]") + "\n" + _fenced("[1, 2,")
    assert parse_ranking(reply, candidates=2) is None


def test_a_final_block_cut_off_before_its_closing_fence_is_no_ranking() -> None:
    # WHY (PR #2177 second review): a reply that runs out of output tokens while writing its
    # corrected list leaves a json fence that never closes. The pattern sees closed blocks
    # only, so the draft was the last block found and was graded.
    reply = _fenced("[2, 1]") + "\nCorrected:\n```json\n[1, 2"
    assert parse_ranking(reply, candidates=2) is None


def test_an_opened_and_empty_final_block_is_no_ranking() -> None:
    # Cut off right after the opening fence: the Candidate had started to replace its draft.
    reply = _fenced("[2, 1]") + "\nCorrected:\n```json"
    assert parse_ranking(reply, candidates=2) is None


def test_text_after_the_last_block_does_not_unread_it() -> None:
    # Only a json fence opened on a line of its own after the last block withdraws it.
    reply = _fenced("[2, 1]") + "\nI ranked passage 2 first because it answers the question."
    assert parse_ranking(reply, candidates=2) == [2, 1]


@pytest.mark.parametrize(
    "remark",
    [
        pytest.param("\nI gave the list in a ```json fence as asked.", id="in-a-sentence"),
        pytest.param("\nThe format was `` ```json `` as the task said.", id="in-inline-code"),
        pytest.param(" ```json", id="on-the-closing-fence's-own-line"),
    ],
)
def test_naming_the_json_fence_after_the_last_block_does_not_unread_it(remark: str) -> None:
    # WHY (Fidelity Record D13, 2026-12-08): the cut-off rule first looked for the fence's
    # text anywhere after the last block, so a complete final list scored 0 when a closing
    # remark merely named the fence. A block is opened at the start of a line; a mention is not.
    assert parse_ranking(_fenced("[2, 1]") + remark, candidates=2) == [2, 1]


def test_an_indented_final_block_cut_off_is_no_ranking() -> None:
    # A fence inside a list item is indented; it is still the start of a block.
    reply = _fenced("[2, 1]") + "\n- Corrected:\n  ```json\n  [1, 2"
    assert parse_ranking(reply, candidates=2) is None


def test_three_backticks_inside_a_string_end_the_block_early() -> None:
    # A known limit of matching each block alone (Fidelity Record D12): the block is cut at
    # the backticks inside the string, what is left is not JSON, and the reply is no ranking.
    # `rerank.py`'s greedy pattern reads this list. Pinned so a change to it is a decision.
    assert parse_ranking(_fenced('[2, "```", 1]'), candidates=3) is None


def test_drops_numbers_outside_the_candidates_and_repeats() -> None:
    # 0 and 4 name no passage; the second 2 is a repeat and the first position stands.
    assert parse_ranking(_fenced("[2, 0, 4, 2, 1]"), candidates=3) == [2, 1]


def test_drops_entries_that_are_not_whole_numbers() -> None:
    # WHY booleans are named: `True == 1` in Python, so an unguarded check reads `true` as
    # passage 1. 2.0, null, a nested list and text that is not all digits name no passage.
    reply = _fenced('[true, 2.0, null, [1], "two", "[2]", "2.0", "-1", "", 3]')
    assert parse_ranking(reply, candidates=3) == [3]


def test_a_repeated_number_keeps_its_first_place() -> None:
    # WHY its own test (PR #2177 second review): in `[2, 0, 4, 2, 1]` above, keeping the LAST
    # 2 also gives `[2, 1]`, so that test passes either way. Here keep-last gives `[1, 2]`.
    # `rerank.py` gives a repeat its last place; first place is a Named Deviation.
    assert parse_ranking(_fenced("[2, 1, 2]"), candidates=3) == [2, 1]


def test_reads_a_passage_number_written_as_a_digit_string() -> None:
    # WHY (Named Deviation, requester's decision 2026-12-02): the prompt asks for "a list of
    # ids in a json format" and shows no example, so `["3", "1"]` is a fair reading of it. In
    # the first 240-Case run, 35 replies were written this way and each had scored 0.
    assert parse_ranking(_fenced('["3", "1", "2"]'), candidates=3) == [3, 1, 2]


def test_digit_strings_obey_the_same_range_and_repeat_rules_as_numbers() -> None:
    # "0" and "4" name no passage; "2" repeats the number 2 and the first position stands.
    assert parse_ranking(_fenced('[2, "0", "4", "2", "1"]'), candidates=3) == [2, 1]


def test_a_digit_string_too_long_to_name_a_passage_is_dropped() -> None:
    # WHY: `int()` raises ValueError past 4,300 digits. No passage number needs more than
    # nine, so a longer string is dropped like any other entry that names no passage.
    reply = _fenced('["' + "1" * 5000 + '", "0000000002", "2", "000000001"]')
    assert parse_ranking(reply, candidates=3) == [2, 1]


def test_an_empty_list_is_a_ranking_of_nothing() -> None:
    assert parse_ranking(_fenced("[]"), candidates=3) == []


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param("", id="empty"),
        pytest.param("The ranking is 3, 1, 2.", id="prose"),
        pytest.param("[3, 1, 2]", id="bare-list"),
        pytest.param("```\n[3, 1, 2]\n```", id="fence-without-json"),
        pytest.param(_fenced("[3, 1,"), id="broken-json"),
        pytest.param(_fenced('{"ranking": [3, 1, 2]}'), id="object"),
        pytest.param("```json\n[3, 1, 2]", id="unclosed-fence"),
        # INVARIANT: a reply the reader cannot read is "no ranking", never an error. Python
        # refuses to turn more than 4,300 digits into an int (ValueError), and a list nested
        # past the recursion limit raises RecursionError; neither is a JSONDecodeError.
        pytest.param(_fenced("[" + "1" * 5000 + "]"), id="number-too-long-for-an-int"),
        pytest.param(_fenced("[" * 100_000 + "]" * 100_000), id="nested-past-the-recursion-limit"),
    ],
)
def test_no_readable_list_is_no_ranking(reply: str) -> None:
    # INVARIANT: `None`, never a default order. The scorer turns it into a 0 that says why.
    assert parse_ranking(reply, candidates=3) is None

"""BRIGHT reranking's two pure steps: read a ranking out of a reply, score it by nDCG@10.

FEATURE: BRIGHT reranking Benchmark (`docs/spec/2026-11-20-bright-rerank-task.md`, D5 and D7).

Think of a judge at a tasting who was handed numbered glasses and asked to write the numbers
down from best to worst. `parse_ranking` reads the numbers off the card; `ndcg_at_10` pays for
each good glass in the first ten places, most for first place and less for each place after.

Worked example: gold ids `{a, b, c}`, reply order `[a, x, b, y]`. `a` is at rank 1 and earns
1/log2(2) = 1.0; `b` is at rank 3 and earns 1/log2(4) = 0.5; DCG = 1.5. The best possible order
puts all three gold ids first: 1.0 + 0.631 + 0.5 = 2.131. nDCG@10 = 1.5 / 2.131 = 0.704.

INVARIANT: for the same order, `ndcg_at_10` equals `pytrec_eval`'s `ndcg_cut_10`, which is what
BRIGHT's `calculate_retrieval_metrics` reports. `pytrec_eval` is a C extension, so the formula
is restated here and pinned to its outputs by `test_local_task_bright_rerank_scoring.py`.

References:
    - BRIGHT `rerank.py` and `retrievers.py`: https://github.com/xlang-ai/BRIGHT
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Sequence

CUTOFF = 10

# WHY non-greedy, unlike `rerank.py`'s one greedy pattern: theirs spans from the first
# ```json to the last fence, so a reply with two fenced blocks never parses there. Here each
# block is matched alone and only the last one is read (`parse_ranking`).
# The cost (Fidelity Record D12): a block ends at the FIRST three backticks after its
# opening fence. A list holding three backticks inside a string is cut there and does not
# parse, so it scores 0 here though `rerank.py` reads it. No recorded reply has that shape.
_JSON_FENCE = re.compile(r"```json\s*(.+?)```", re.DOTALL)
# A json fence at the start of a line, indented or not. WHY the line start (Fidelity Record
# D13): a reply may NAME the fence in a closing sentence ("I gave the list in a ```json
# fence"), and that is not a block the Candidate began. WHY `\n` and not `^`: the text searched
# starts right after a closing fence, which is the middle of a line.
_JSON_OPENER = re.compile(r"\n[ \t]*```json")
# WHY at most nine digits: no passage number needs more, and `int()` raises ValueError on a
# string past Python's 4,300-digit limit. A longer string names no passage and is dropped.
_DIGITS = re.compile(r"[0-9]{1,9}")


def parse_ranking(reply: str, *, candidates: int) -> list[int] | None:
    """The passage numbers the reply ranked, best first, or `None` when it ranked nothing.

    Args:
        reply: the Candidate's whole reply.
        candidates: how many numbered passages the prompt showed (K); valid numbers are 1..K.

    Returns:
        The passage numbers in 1..K (`3` or `"3"`) of the LAST fenced JSON block, first
        occurrence only. `None` when the reply has no fenced block, or its last one is not a
        JSON list: the caller scores that 0 and says so, it never falls back to the
        retriever's order (spec D5).

    INVARIANT: only the last fenced block is the answer. An earlier block is a draft the
    Candidate replaced, so it is never graded, even when the last block cannot be read or
    was cut off before its closing fence (PR #2177 review; the requester's decisions of
    2026-12-07 and, for the cut-off block, 2026-12-08, for the owner to confirm on the PR).

    INVARIANT: never raises on a reply. A scorer error drops the Case from the mean; a reply
    nobody can read must count 0 instead.
    """

    value: object = _last_block(reply)
    return _valid_numbers(value, candidates) if isinstance(value, list) else None


def _last_block(reply: str) -> object:
    """What the last fenced json block holds; `None` when none, unreadable or left unclosed."""

    last: re.Match[str] | None = None
    for last in _JSON_FENCE.finditer(reply):
        pass
    # WHY the second test (PR #2177 second review): the pattern matches closed blocks only. A
    # reply cut off while writing its corrected list leaves a json fence that never closes,
    # and the draft before it would be the last block found. A json fence opened after the
    # last closed block, on a line of its own, means the Candidate had started to replace it.
    if last is None or _JSON_OPENER.search(reply, last.end()):
        return None
    try:
        return json.loads(last.group(1))
    # WHY these two and not JSONDecodeError alone: a number past 4,300 digits raises a plain
    # ValueError (JSONDecodeError is a subclass), and a list nested past the recursion limit
    # raises RecursionError.
    except (ValueError, RecursionError):
        return None


def _valid_numbers(entries: Sequence[object], candidates: int) -> list[int]:
    ranking: list[int] = []
    for entry in entries:
        number: int | None = _passage_number(entry)
        if number is not None and 1 <= number <= candidates and number not in ranking:
            ranking.append(number)
    return ranking


def _passage_number(entry: object) -> int | None:
    """The passage number one list entry names: `3` or `"3"`, and nothing else."""

    # WHY `type(...) is int`: `True == 1` and `2.0 == 2`, so an isinstance or equality
    # check would read `true` as passage 1.
    if type(entry) is int:
        return entry
    # WHY digit strings count (a Named Deviation; `rerank.py` keeps only its integer map's
    # keys): the prompt asks for "a list of ids in a json format" with no example, so
    # `["3", "1"]` answers it as well as `[3, 1]`. Dropping them scored a correct ranking 0
    # for how it was typed. Only ASCII digits: "2.0", "[2]" and "-1" stay unread.
    if isinstance(entry, str) and _DIGITS.fullmatch(entry):
        return int(entry)
    return None


def ndcg_at_10(ranked: Sequence[str], gold: Collection[str]) -> float:
    """nDCG@10 with binary gain: the share of the best possible score this order earned.

    Args:
        ranked: document ids, best first. Ids past the tenth earn nothing.
        gold: every gold id of the question, including any the retriever never returned.

    INVARIANT: the ideal DCG counts ALL gold ids (cut at ten), not only those among the
    candidates, so a question whose gold documents the retriever missed cannot reach 1.0.
    """

    if not gold:
        raise ValueError("the question has no gold documents")
    relevant: frozenset[str] = frozenset(gold)
    earned: float = sum(
        _discount(rank) for rank, doc_id in enumerate(ranked[:CUTOFF]) if doc_id in relevant
    )
    ideal: float = sum(_discount(rank) for rank in range(min(len(relevant), CUTOFF)))
    return earned / ideal


def _discount(rank: int) -> float:
    """What a gold document at 0-based `rank` earns: 1.0 at the top, 0.289 in tenth place."""

    return 1.0 / math.log2(rank + 2)

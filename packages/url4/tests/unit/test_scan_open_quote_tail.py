"""An open quote tail is scanned once, not once per later quote.

``skip_quoted`` treats a ``'`` that never closes as a literal, but learning that
takes a scan to the end of the text. Every later ``'`` in that text is open too,
so scanning again for each one made a run of ``\\'`` pairs cost quadratic time — and so
did callers that rescan one text across calls (``balanced_body`` per group). The
same holds for JSON ``"`` strings. These tests pin exact parity with the original
scanners on arbitrary input in any call order, and a linear bound on the
characters each scanner reads — alone, consumed in turn with other scans, and
while another thread rescans a text of its own.

FEATURE: url4 expression parsing (the shared depth/quote-aware scanners).
STORY: as a node operator I parse expressions I do not control; a crafted run of
unterminated quotes must not stall the node.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import SupportsIndex

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from url4.core._scan import (
    balanced_body,
    balanced_braces,
    find_unquoted,
    iter_iteration_stars,
    iter_non_string_chars,
    iter_top_level,
    skip_quoted,
)
from url4.core._splitters import _depth0_opener
from url4.core.grammar import _parse_bare
from url4.core.render import _braces_end
from url4.dag._remote_walk import _unquoted
from url4.dag.semantics.ensemble import _json_blob_spans

# --- the scanners as they were before the open-tail shortcut: the parity oracle ---


def _ref_skip_quoted(text: str, i: int) -> int:
    j = i + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == "'":
            return j + 1
        else:
            j += 1
    return i + 1


def _ref_iter_top_level(expr: str) -> Iterator[tuple[int, str]]:
    depth = 0
    i = 0
    while i < len(expr):
        ch = expr[i]
        if ch == "'":
            end = _ref_skip_quoted(expr, i)
            if end == i + 1 and depth == 0:
                yield i, ch
            i = end
            continue
        if ch in "({":
            depth += 1
        elif ch in ")}":
            depth = max(depth - 1, 0)
        elif depth == 0:
            yield i, ch
        i += 1


def _ref_iter_non_string_chars(text: str) -> Iterator[tuple[int, str]]:
    i = 0
    while i < len(text):
        if text[i] == '"':
            j = i + 1
            while j < len(text) and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if j < len(text):
                i = j + 1
                continue
        yield i, text[i]
        i += 1


def _ref_balanced_braces(text: str, start: int) -> int | None:
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "'":
            i = _ref_skip_quoted(text, i)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _ref_balanced_body(text: str, start: int) -> str | None:
    depth = 1
    j = start
    while j < len(text) and depth > 0:
        ch = text[j]
        if ch == "'":
            j = _ref_skip_quoted(text, j)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        j += 1
    return text[start : j - 1] if depth == 0 else None


def _ref_find_unquoted(text: str, chars: str, start: int) -> int | None:
    i = start
    while i < len(text):
        if text[i] == "'":
            i = _ref_skip_quoted(text, i)
            continue
        if text[i] in chars:
            return i
        i += 1
    return None


_REF_QUOTE_RUN = re.compile(r"'(?:\\.|[^'\\])*'", re.DOTALL)

# Quote-dense text: both quote kinds, escapes, and every bracket the scanners track.
_CHARS = ["'", "'", "\\", "\\", '"', "(", ")", "{", "}", "a", " ", ","]
_TEXTS = st.lists(st.sampled_from(_CHARS), max_size=40).map("".join)


@settings(max_examples=300)
@given(text=_TEXTS, other=_TEXTS, data=st.data())
def test_skip_quoted_matches_the_original_in_any_call_order(
    text: str, other: str, data: st.DataObject
) -> None:
    # INVARIANT: an answer never depends on what was asked before — no call order, and
    # no interleaving with another text, can change what ``skip_quoted`` returns, for
    # any index the original accepted (negative ones count from the end, as before).
    for i in data.draw(st.permutations(range(-len(text) - 1, len(text) + 2))):
        assert skip_quoted(text, i) == _ref_skip_quoted(text, i)
        k = i % (len(other) + 1)
        assert skip_quoted(other, k) == _ref_skip_quoted(other, k)


@settings(max_examples=300)
@given(text=_TEXTS)
def test_each_full_text_scanner_matches_the_original(text: str) -> None:
    assert list(iter_top_level(text)) == list(_ref_iter_top_level(text))
    assert list(iter_non_string_chars(text)) == list(_ref_iter_non_string_chars(text))
    assert _unquoted(text) == _REF_QUOTE_RUN.sub(" ", text)


@settings(max_examples=300)
@given(text=_TEXTS, data=st.data())
def test_each_positional_scanner_matches_the_original_from_any_start(
    text: str, data: st.DataObject
) -> None:
    for start in data.draw(st.permutations(range(len(text) + 1))):
        assert balanced_braces(text, start) == _ref_balanced_braces(text, start)
        assert balanced_body(text, start) == _ref_balanced_body(text, start)
        assert find_unquoted(text, "(}", start) == _ref_find_unquoted(text, "(}", start)


# --- linear work: a str that counts its index reads ---------------------------------


class _CountingStr(str):
    """A ``str`` that counts ``text[i]`` and slice reads, to bound scanner work exactly."""

    reads: int

    def __new__(cls, value: str) -> _CountingStr:
        counted = super().__new__(cls, value)
        counted.reads = 0
        return counted

    def __getitem__(self, key: SupportsIndex | slice, /) -> str:
        self.reads += 1
        return super().__getitem__(key)


_N = 2_000
_OPEN_RUN = "\\'" * _N  # every quote is escaped, so no quote run ever closes

_LINEAR_CASES: dict[str, tuple[Callable[[str], object], str]] = {
    "iter_top_level": (lambda t: list(iter_top_level(t)), _OPEN_RUN),
    "find_unquoted": (lambda t: find_unquoted(t, "x"), _OPEN_RUN + "x"),
    "balanced_braces": (lambda t: balanced_braces(t, 0), "{" + _OPEN_RUN + "}"),
    "balanced_body": (lambda t: balanced_body(t, 1), "(" + _OPEN_RUN + ")"),
    "iter_non_string_chars": (lambda t: list(iter_non_string_chars(t)), '\\"' * _N),
    "json blob spans": (_json_blob_spans, "{" + '\\"' * _N + "}"),
    "depth-0 groups": (lambda t: _depth0_opener(t, len(t) - 1), "(\\')" * _N),
    "uri groups": (_parse_bare, "https://a/" + "(\\')" * _N),
    "struct braces": (_braces_end, "{" + _OPEN_RUN + "}"),
}


@pytest.mark.parametrize(("scan", "text"), _LINEAR_CASES.values(), ids=_LINEAR_CASES)
def test_a_scanner_reads_each_character_a_bounded_number_of_times(
    scan: Callable[[str], object], text: str
) -> None:
    counted = _CountingStr(text)
    scan(counted)
    # INVARIANT: O(n) — a constant number of reads per character, however many open
    # quotes the text holds (before: one read per remaining character, per quote).
    assert counted.reads <= 4 * len(text)


# --- interleaved scans: what runs between a scan's steps never changes its work ----

_M = 500  # open quotes per text: a quadratic scan reads ~30x the linear bound here

# Scanners that hand control back between steps, each on a text where no quote run
# ever closes and a step is yielded after every quote.
_STEPPED: dict[str, tuple[Callable[[str], Iterator[object]], str]] = {
    "iter_top_level": (iter_top_level, "\\'" * _M),
    "iter_iteration_stars": (iter_iteration_stars, "\\'*()" * _M),
    "iter_non_string_chars": (iter_non_string_chars, '\\"' * _M),
}


@pytest.mark.parametrize(("scan", "text"), _STEPPED.values(), ids=_STEPPED)
def test_scans_consumed_in_turn_each_read_their_own_text_linearly(
    scan: Callable[[str], Iterator[object]], text: str
) -> None:
    alone = list(scan(text))
    texts = [_CountingStr(text) for _ in range(3)]  # equal, but three distinct objects
    in_turn = list(zip(*(scan(t) for t in texts), strict=True))
    # INVARIANT: scans of different texts consumed one step each, round robin, yield
    # what each yields alone, and each still reads O(n) — its work never depends on
    # what the other scans did between its steps.
    assert in_turn == list(zip(alone, alone, alone, strict=True))
    assert all(t.reads <= 4 * len(text) for t in texts)


@pytest.mark.parametrize(("scan", "text"), _STEPPED.values(), ids=_STEPPED)
def test_a_scan_reads_linearly_whatever_runs_between_its_steps(
    scan: Callable[[str], Iterator[object]], text: str
) -> None:
    counted = _CountingStr(text)
    steps: list[object] = []
    for step in scan(counted):
        steps.append(step)
        # Between two steps, a scan of another text finds an open quote of its own.
        assert find_unquoted(_CountingStr("'x"), "x") == 1
    assert steps == list(scan(text))
    assert counted.reads <= 4 * len(text)


class _Interrupted(_CountingStr):
    """A counted ``str`` whose every read first runs a scan of another text."""

    def __getitem__(self, key: SupportsIndex | slice, /) -> str:
        find_unquoted(_CountingStr("'x"), "x")  # finds an open quote of its own
        return super().__getitem__(key)


_SINGLE_SCANS = ("iter_top_level", "find_unquoted", "balanced_braces", "balanced_body")


@pytest.mark.parametrize(
    ("scan", "text"), [_LINEAR_CASES[name] for name in _SINGLE_SCANS], ids=_SINGLE_SCANS
)
def test_a_scan_reads_linearly_even_if_another_scan_runs_inside_each_read(
    scan: Callable[[str], object], text: str
) -> None:
    interrupted = _Interrupted(text)
    # INVARIANT: one scan's work rests on what that scan itself has seen — no state
    # shared with other scans, so not even a scan run mid-read can make it rescan.
    assert scan(interrupted) == scan(text)
    assert interrupted.reads <= 4 * len(text)


def _in_turn(*workers: Sequence[Callable[[], object]]) -> list[list[object]]:
    """Run each worker's calls on a thread of its own, strictly in turn: a1 b1 a2 b2…"""
    turns = [threading.Semaphore(0) for _ in workers]
    turns[0].release()

    def run(me: int, calls: Iterable[Callable[[], object]]) -> list[object]:
        results: list[object] = []
        for call in calls:
            assert turns[me].acquire(timeout=10), "turn never came: a worker failed"
            try:
                results.append(call())
            finally:
                turns[(me + 1) % len(turns)].release()
        return results

    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        futures = [pool.submit(run, me, calls) for me, calls in enumerate(workers)]
        return [future.result() for future in futures]


def test_rescans_of_one_text_stay_linear_while_another_thread_rescans_its_own() -> None:
    # url4's own loops scan ONE text once per group (``_depth0_opener`` and
    # ``_parse_bare`` call ``balanced_body`` per ``(…)``); here two threads each run
    # that loop over a text of their own, taking turns call by call.
    text = "(\\')" * _M  # every group holds an escaped quote: no run ever closes
    texts = [_CountingStr(text) for _ in range(2)]
    workers = [[partial(balanced_body, t, 4 * k + 1) for k in range(_M)] for t in texts]
    results = _in_turn(*workers)
    # INVARIANT: what lets the later calls skip a tail already known to be open is
    # kept per thread — another thread rescanning its own text cannot evict it.
    assert results == [["\\'"] * _M] * 2
    assert all(t.reads <= 4 * len(text) for t in texts)


# --- negative starts: indices still only grow, so nothing changes ------------------

_POSITIONAL: list[tuple[Callable[[str, int], object], Callable[[str, int], object]]] = [
    (balanced_braces, _ref_balanced_braces),
    (balanced_body, _ref_balanced_body),
    (lambda t, s: find_unquoted(t, "(}", s), lambda t, s: _ref_find_unquoted(t, "(}", s)),
]


def _outcome(call: Callable[[], object]) -> object:
    """What ``call`` returns, or the type it raises (a start before the text's first index)."""
    try:
        return call()
    except IndexError as exc:
        return type(exc)


@settings(max_examples=300)
@given(text=_TEXTS, data=st.data())
def test_each_positional_scanner_matches_the_original_from_a_negative_start(
    text: str, data: st.DataObject
) -> None:
    # INVARIANT: a negative start counts from the end and the scan walks on through
    # index 0, as before. Its indices still only grow, so a run found open still
    # proves every later run open — a negative start changes no answer.
    for start in data.draw(st.permutations(range(-len(text) - 1, 0))):
        for scan, ref in _POSITIONAL:
            assert _outcome(partial(scan, text, start)) == _outcome(partial(ref, text, start))

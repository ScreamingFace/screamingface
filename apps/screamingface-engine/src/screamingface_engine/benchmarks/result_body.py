"""The Candidate Result body, written as JSON text one piece at a time.

FEATURE memory fix 3 (OME-1835), unit 1. A Candidate Result body is a head plus one compact
JSON fragment per Case. ``write_result_body`` writes the same bytes as
``compact_json(as_payload())`` without the whole dict tree or one whole str.
INVARIANT: byte identity with ``compact_json(CandidateResult.as_payload())``, including key
order (``inverted_grade`` and ``scores`` come after ``cases``), NaN, and ``ensure_ascii=False``.
Do NOT use world/streamed_json.py (it sets allow_nan=False) or model_dump_json (another encoder).
FEATURE (C15): a ``candidate-result.v2`` body (the head's ``schema``) is encoded strictly: the same
bytes for finite values, but a non-finite number raises ValueError and a lone surrogate raises
UnicodeEncodeError, so no stored v2 body holds either. A v1 body keeps the bytes above, NaN
included.
This module is a leaf (it imports only contract), so grading_endpoints imports it at module level.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from screamingface_engine.benchmarks.contract import CANDIDATE_RESULT_SCHEMA_V2, CandidateResult


def compact_json(value: object) -> str:
    """Encode a deterministic endpoint result without ASCII loss or padding."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def strict_compact_json(value: object) -> str:
    """``compact_json`` for a v2 body: the same bytes, or an error for a value v2 never stores.

    Raises:
        ValueError: ``value`` holds NaN, Infinity or -Infinity.
        UnicodeEncodeError: ``value`` holds text that is not valid UTF-8 (a lone surrogate).
    """

    return _utf8(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


def payload_json(payload: Mapping[str, Any]) -> str:
    """A whole Candidate result payload as text, by the encoder its ``schema`` names."""

    return strict_compact_json(payload) if _is_v2(payload) else compact_json(payload)


class ResultBody(Protocol):
    def head(self) -> dict[str, Any]:
        """The top-level payload in wire key order, with 'cases' == []."""
        ...

    def case_fragments(self) -> Iterator[str]:
        """Each Case as compact JSON, in roll-call order."""
        ...


@dataclass(frozen=True, slots=True)
class HeldResultBody:
    """A finished CandidateResult held in memory (unit 1). Unit 2 adds a parked body."""

    result: CandidateResult

    def head(self) -> dict[str, Any]:
        # WHY model_copy: model_copy does not validate. It shares the other fields and drops
        # only the Case list, so exclude_if on inverted_grade/scores still applies.
        return self.result.model_copy(update={"cases": []}).as_payload()

    def case_fragments(self) -> Iterator[str]:
        v2 = self.result.schema_version == CANDIDATE_RESULT_SCHEMA_V2
        encode = strict_compact_json if v2 else compact_json
        for case in self.result.cases:
            yield encode(case.model_dump(by_alias=True))


def write_result_body(body: ResultBody, write: Callable[[str], None]) -> None:
    """Write ``body`` as compact JSON text to ``write``, one piece at a time.

    The pieces joined are byte-identical to ``compact_json(as_payload())``: the head keys in
    wire order, with the Case fragments in place of ``cases``. A v2 head writes every piece
    strictly (``strict_compact_json``); a Case fragment, already text, is checked for strict UTF-8.
    """

    head = body.head()
    v2 = _is_v2(head)
    encode = strict_compact_json if v2 else compact_json
    write("{")
    for index, (key, value) in enumerate(head.items()):
        if index:
            write(",")
        write(encode(key))
        write(":")
        if key == "cases":
            _write_cases(body, write, check=_utf8 if v2 else None)
        else:
            write(encode(value))
    write("}")


def _write_cases(
    body: ResultBody, write: Callable[[str], None], *, check: Callable[[str], str] | None
) -> None:
    write("[")
    for index, fragment in enumerate(body.case_fragments()):
        if index:
            write(",")
        write(fragment if check is None else check(fragment))
    write("]")


def encode_result_body(body: ResultBody) -> str:
    """The whole body as one str (tests and small callers only)."""

    parts: list[str] = []
    write_result_body(body, parts.append)
    return "".join(parts)


def _is_v2(payload: Mapping[str, Any]) -> bool:
    return payload.get("schema") == CANDIDATE_RESULT_SCHEMA_V2


def _utf8(text: str) -> str:
    # WHY encode: `ensure_ascii=False` keeps a lone surrogate as is; strict UTF-8 refuses it.
    text.encode("utf-8")
    return text


__all__ = [
    "HeldResultBody",
    "ResultBody",
    "compact_json",
    "encode_result_body",
    "payload_json",
    "strict_compact_json",
    "write_result_body",
]

"""The dataset-id table: its two parity hashes and its strict codec (OME-1821).

FEATURE (OME-1821): a researcher who froze a split in the dataset's own ids maps them to Case
ids in one call and checks parity themselves with two hashes per Case.

INVARIANT: the two hash definitions are pinned here by golden vectors. The SDK pins the same two
hex strings (PR 2), so a change to either definition fails on both sides, never on one.
INVARIANT: the decoder is strict. A table that is not exactly the v1 shape is refused, so a
hand-edited or truncated table never answers a lookup.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_FILE,
    CASE_IDS_SCHEMA,
    CASE_PARITY,
    CaseIdRow,
    CaseIdTable,
    choice_order_sha256,
    decode_case_ids,
    encode_case_ids,
    prompt_sha256,
)

# INVARIANT: copied into the SDK's conformance test (PR 2); change both or neither.
_PROMPT_VECTOR = "52cb6b5e4a038af1756708f98afb718a08c75b87b2f03dbee4dd9c8139c15c5e"
_CHOICES_VECTOR = "b39e6ab924823138a38f18ef3c8012d0539ab52305f4de2931d6d135e8bc9239"
_DIGEST = "b" * 64


def _row(case_id: int, dataset_id: str, choices: list[str] | None = None) -> CaseIdRow:
    return CaseIdRow(
        case_id=case_id,
        dataset_id=dataset_id,
        prompt_sha256=prompt_sha256(f"question {case_id}"),
        choice_order_sha256=choice_order_sha256(choices),
    )


def _table(**overrides: Any) -> CaseIdTable:
    fields: dict[str, Any] = {
        "benchmark_key": "lab_bench_seqqa",
        "case_digest": _DIGEST,
        "case_count": 2,
        "id_kind": "dataset",
        "rows": (_row(1, "1355683c-a"), _row(2, "9f00-b", ["4", "5"])),
    }
    fields.update(overrides)
    return CaseIdTable(**fields)


def _body(table: CaseIdTable) -> dict[str, Any]:
    decoded: dict[str, Any] = json.loads(encode_case_ids(table))
    return decoded


def _raw(body: Any) -> bytes:
    return json.dumps(body).encode("utf-8")


# ── the two hashes ───────────────────────────────────────────────────────────


def test_the_prompt_hash_is_the_sha256_of_the_input_bytes() -> None:
    assert prompt_sha256("What is 2+2?") == _PROMPT_VECTOR


def test_the_choice_order_hash_is_the_sha256_of_compact_json() -> None:
    assert choice_order_sha256(["4", "5"]) == _CHOICES_VECTOR


def test_a_case_without_choices_has_no_choice_order_hash() -> None:
    assert choice_order_sha256(None) is None


def test_non_ascii_input_hashes_its_utf8_bytes() -> None:
    """WHY: a researcher recomputes the hash from the text they hold; UTF-8 is the one encoding."""

    assert prompt_sha256("Größe?") == (
        "a517c0991f9c5e6b86b3af5d17f8ccf6daebf6b8db63b2639c68ca07ac8549df"
    )
    # Not escaped first: ö escapes would hash to something no reader could recompute.
    assert choice_order_sha256(["ö"]) != choice_order_sha256(["\\u00f6"])


def test_reordered_choices_hash_differently() -> None:
    assert choice_order_sha256(["5", "4"]) != _CHOICES_VECTOR


# ── the codec ────────────────────────────────────────────────────────────────


def test_the_file_name_schema_and_parity_names_are_pinned() -> None:
    assert CASE_IDS_FILE == "case_ids.json"
    assert CASE_IDS_SCHEMA == "screamingface.case-ids.v1"
    assert CASE_PARITY == "screamingface.case-parity.v1"


def test_a_table_round_trips() -> None:
    table = _table()

    assert decode_case_ids(encode_case_ids(table)) == table


def test_the_encoding_is_indented_json_ending_in_a_newline() -> None:
    raw: bytes = encode_case_ids(_table())

    assert raw.endswith(b"}\n")
    assert raw.startswith(b'{\n  "schema": "screamingface.case-ids.v1",')
    body: dict[str, Any] = json.loads(raw)
    assert list(body) == [
        "schema",
        "benchmark_key",
        "case_digest",
        "case_count",
        "id_kind",
        "parity",
        "rows",
    ]
    assert body["rows"][1] == {
        "case_id": 2,
        "dataset_id": "9f00-b",
        "prompt_sha256": prompt_sha256("question 2"),
        "choice_order_sha256": _CHOICES_VECTOR,
    }


def test_a_positional_table_round_trips_with_no_rows() -> None:
    table = _table(id_kind="positional", rows=(), case_count=600)

    assert decode_case_ids(encode_case_ids(table)) == table


def test_the_encoding_is_deterministic() -> None:
    assert encode_case_ids(_table()) == encode_case_ids(_table())


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda body: body.update(schema="screamingface.case-ids.v2"), "schema"),
        (lambda body: body.update(parity="other"), "parity"),
        (lambda body: body.update(extra=1), "keys"),
        (lambda body: body.pop("rows"), "keys"),
        (lambda body: body.update(case_digest="B" * 64), "case_digest"),
        (lambda body: body.update(case_count=True), "case_count"),
        (lambda body: body.update(case_count=3), "rows"),
        (lambda body: body.update(id_kind="hand"), "id_kind"),
        (lambda body: body.update(benchmark_key=""), "benchmark_key"),
        (lambda body: body["rows"].reverse(), "order"),
        (lambda body: body["rows"][1].update(dataset_id="1355683c-a"), "repeat"),
        (lambda body: body["rows"][0].update(dataset_id=17), "dataset_id"),
        (lambda body: body["rows"][0].update(dataset_id=""), "dataset_id"),
        (lambda body: body["rows"][0].update(prompt_sha256="x"), "prompt_sha256"),
        (lambda body: body["rows"][0].update(choice_order_sha256="x"), "choice_order_sha256"),
        (lambda body: body["rows"][0].update(case_id=True), "order"),
        (lambda body: body["rows"][0].pop("case_id"), "keys"),
        (lambda body: body.update(rows={}), "rows"),
    ],
)
def test_decode_refuses_a_table_that_is_not_exactly_v1(mutate: Any, reason: str) -> None:
    body: dict[str, Any] = _body(_table())
    mutate(body)

    with pytest.raises(ValueError, match=reason):
        decode_case_ids(_raw(body))


@pytest.mark.parametrize("kind", ["positional", "repeated"])
def test_decode_refuses_rows_under_a_kind_that_maps_nothing(kind: str) -> None:
    body: dict[str, Any] = _body(_table())
    body["id_kind"] = kind

    with pytest.raises(ValueError, match="rows"):
        decode_case_ids(_raw(body))


@pytest.mark.parametrize("raw", [b"", b"[]", b"not json", b"\xff"])
def test_decode_refuses_a_body_that_is_not_a_json_object(raw: bytes) -> None:
    with pytest.raises(ValueError):
        decode_case_ids(raw)


def test_a_table_refuses_rows_that_do_not_match_its_count() -> None:
    with pytest.raises(ValueError, match="rows"):
        _table(case_count=3)


@pytest.mark.parametrize("case_id", [0, -1, "1", 1.0])
def test_a_row_refuses_a_case_id_that_is_not_a_positive_integer(case_id: Any) -> None:
    with pytest.raises(ValueError, match="case_id"):
        CaseIdRow(case_id, "q", prompt_sha256("q"), None)

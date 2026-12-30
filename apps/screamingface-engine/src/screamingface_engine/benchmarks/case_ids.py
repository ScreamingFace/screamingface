"""Dataset ids to Case ids: the table, its two parity hashes and the lookup port (OME-1821).

FEATURE (OME-1821): a researcher froze a split in the dataset's own ids (LAB-Bench
``1355683c-…``); our runs take Case ids (positions 1..N, OME-1739). Case Preparation keeps
each Case's dataset id beside two hashes, and ``POST /v1/benchmarks/{id}/case-ids`` maps a
list of dataset ids to Case ids in one call.
STORY: as a researcher, I run exactly my held-out questions on a Benchmark, and check with
the hashes that each Case is the question I froze, without asking the owner for a hand map.

Think of the table as the index at the back of a book: the dataset id is the term, the Case id
is the page, and the two hashes let the reader check the page says what they expect. One
file per Benchmark, ``case_ids.json``::

    {"schema": "screamingface.case-ids.v1", "benchmark_key": "lab_bench_seqqa",
     "case_digest": "b11b…", "case_count": 600, "id_kind": "dataset",
     "parity": "screamingface.case-parity.v1",
     "rows": [{"case_id": 1, "dataset_id": "1355683c-…",
               "prompt_sha256": "…", "choice_order_sha256": "…" | null}, …]}

INVARIANT: the dataset id never enters a ``PreparedCase``: a new key there would move the Case
Digest of every sealed Benchmark. The table is a sidecar beside the sealed Cases.
INVARIANT: core owns the format and the lookup; the inspect plugin writes the table and binds
a :class:`CaseIdSource` into ``Benchmark.case_ids``. Nothing here imports a plugin.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, cast, runtime_checkable

from screamingface_engine.benchmarks.selection import MAX_SELECTED_CASE_IDS

#: The table's file name inside a prepared bundle (written beside ``provenance.json``).
CASE_IDS_FILE: str = "case_ids.json"
#: The table's format name. A new shape is a new name, never an edit of this one.
CASE_IDS_SCHEMA: str = "screamingface.case-ids.v1"
#: The name of the hash definition below (``prompt_sha256``, ``choice_order_sha256``).
#: INVARIANT: the SDK pins the same string (PR 2's conformance test); a new definition is a
#: new name, so a client never compares hashes made two different ways.
CASE_PARITY: str = "screamingface.case-parity.v1"
#: The summary key Case Preparation sets when the table it just built differs from the
#: committed one; the prepare CLI fails on it by name in every mode (D1, owner 2026-12-09).
CASE_IDS_MISMATCH_KEY: str = "case_ids_mismatch"

#: How a Benchmark's Samples are named (D2). ``dataset``: real, unique ids, mappable.
#: ``positional``: a Sample with no id, or ids that are exactly the integers 1..N (inspect's
#: ``auto_id``), so an id is only a position. ``repeated``: two Cases share an id.
type IdKind = Literal["dataset", "positional", "repeated"]
#: INVARIANT: the same three words as ``IdKind``, in its order.
ID_KINDS: tuple[str, ...] = ("dataset", "positional", "repeated")

_HEX64 = re.compile(r"[0-9a-f]{64}")
_TABLE_KEYS: tuple[str, ...] = (
    "schema",
    "benchmark_key",
    "case_digest",
    "case_count",
    "id_kind",
    "parity",
    "rows",
)
_ROW_KEYS: tuple[str, ...] = ("case_id", "dataset_id", "prompt_sha256", "choice_order_sha256")


def prompt_sha256(input_text: str) -> str:
    """The sha256 of the UTF-8 bytes of a Case's input, as sealed in ``cases.json`` (D3).

    WHY the sealed input and not the served bytes: on a ``candidate_input_envelope`` row the
    Cases route wraps the input in a JSON message envelope, so the bytes a Candidate receives
    differ from what is hashed here. The researcher hashes the question text itself.

    Example: ``prompt_sha256("What is 2+2?")`` is ``52cb6b5e…c15c5e``.
    """

    return hashlib.sha256(input_text.encode("utf-8")).hexdigest()


def choice_order_sha256(choices: Sequence[str] | None) -> str | None:
    """The sha256 of the Case's choices as compact JSON (``["4","5"]``), or None without any.

    WHY order is hashed: the answer letter indexes the choices, so the same options in another
    order are another question. ``ensure_ascii=False``: a reader recomputes it from the text.
    """

    if choices is None:
        return None
    compact: str = json.dumps(list(choices), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class CaseIdRow:
    """One Case of the table: its Case id, the dataset's own id, and the two parity hashes."""

    case_id: int
    dataset_id: str
    prompt_sha256: str
    choice_order_sha256: str | None

    def __post_init__(self) -> None:
        if isinstance(self.case_id, bool) or not isinstance(self.case_id, int) or self.case_id < 1:
            raise ValueError(
                f"case-ids row: case_id must be a positive integer, got {self.case_id!r}"
            )
        if not isinstance(self.dataset_id, str) or not self.dataset_id:
            raise ValueError(f"case-ids row {self.case_id}: dataset_id must be non-empty text")
        if not _is_hex64(self.prompt_sha256):
            raise ValueError(f"case-ids row {self.case_id}: prompt_sha256 must be 64 hex")
        if self.choice_order_sha256 is not None and not _is_hex64(self.choice_order_sha256):
            raise ValueError(f"case-ids row {self.case_id}: choice_order_sha256 must be 64 hex")

    def as_json(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "dataset_id": self.dataset_id,
            "prompt_sha256": self.prompt_sha256,
            "choice_order_sha256": self.choice_order_sha256,
        }


@dataclass(frozen=True, slots=True)
class CaseIdTable:
    """One Benchmark's table, sealed for one Case Digest.

    INVARIANT: under ``dataset`` the rows are Cases 1..case_count in order, ids distinct;
    under ``positional`` or ``repeated`` there are no rows, so nothing can be mapped.
    """

    benchmark_key: str
    case_digest: str
    case_count: int
    id_kind: IdKind
    rows: tuple[CaseIdRow, ...]

    def __post_init__(self) -> None:
        self._check_header()
        if self.id_kind != "dataset":
            if self.rows:
                raise ValueError(f"case-ids table: rows must be empty under {self.id_kind}")
            return
        self._check_rows()

    def _check_header(self) -> None:
        if not isinstance(self.benchmark_key, str) or not self.benchmark_key:
            raise ValueError("case-ids table: benchmark_key must be non-empty text")
        if not _is_hex64(self.case_digest):
            raise ValueError("case-ids table: case_digest must be 64 lowercase hex")
        if (
            isinstance(self.case_count, bool)
            or not isinstance(self.case_count, int)
            or self.case_count < 1
        ):
            raise ValueError("case-ids table: case_count must be a positive integer")
        if self.id_kind not in ID_KINDS:
            raise ValueError(f"case-ids table: id_kind must be one of {ID_KINDS}")

    def _check_rows(self) -> None:
        if len(self.rows) != self.case_count:
            raise ValueError(
                f"case-ids table: {len(self.rows)} rows for case_count {self.case_count}"
            )
        for position, row in enumerate(self.rows, start=1):
            if row.case_id != position:
                raise ValueError(f"case-ids table: row {position} is out of order")
        if len({row.dataset_id for row in self.rows}) != len(self.rows):
            raise ValueError("case-ids table: a dataset id repeats under id_kind dataset")


def encode_case_ids(table: CaseIdTable) -> bytes:
    """The table as indented JSON plus a newline, like ``write_provenance``; keys in v1 order."""

    body: dict[str, Any] = {
        "schema": CASE_IDS_SCHEMA,
        "benchmark_key": table.benchmark_key,
        "case_digest": table.case_digest,
        "case_count": table.case_count,
        "id_kind": table.id_kind,
        "parity": CASE_PARITY,
        "rows": [row.as_json() for row in table.rows],
    }
    return (json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def decode_case_ids(raw: bytes) -> CaseIdTable:
    """Read a table back, strictly: exactly the v1 keys, types and order, or ValueError.

    Raises:
        ValueError: anything but a v1 table (``UnicodeDecodeError`` and
            ``json.JSONDecodeError`` are ValueErrors too).
    """

    body: object = json.loads(raw.decode("utf-8"))
    if not isinstance(body, dict):
        raise ValueError("case-ids table: the body must be a JSON object")
    table: dict[str, Any] = cast(dict[str, Any], body)
    if set(table) != set(_TABLE_KEYS):
        raise ValueError(f"case-ids table: keys must be exactly {_TABLE_KEYS}")
    if table["schema"] != CASE_IDS_SCHEMA:
        raise ValueError(f"case-ids table: schema must be {CASE_IDS_SCHEMA!r}")
    if table["parity"] != CASE_PARITY:
        raise ValueError(f"case-ids table: parity must be {CASE_PARITY!r}")
    rows: object = table["rows"]
    if not isinstance(rows, list):
        raise ValueError("case-ids table: rows must be a list")
    return CaseIdTable(
        benchmark_key=table["benchmark_key"],
        case_digest=table["case_digest"],
        case_count=table["case_count"],
        id_kind=table["id_kind"],
        rows=tuple(_decoded_row(row) for row in cast(list[object], rows)),
    )


def _decoded_row(row: object) -> CaseIdRow:
    if not isinstance(row, dict) or set(cast(dict[str, Any], row)) != set(_ROW_KEYS):
        raise ValueError(f"case-ids table: each row's keys must be exactly {_ROW_KEYS}")
    fields: dict[str, Any] = cast(dict[str, Any], row)
    if isinstance(fields["case_id"], bool):
        # WHY here: True == 1 would pass the order check below as Case 1.
        raise ValueError("case-ids table: a row's case_id is out of order (a boolean)")
    return CaseIdRow(**fields)


class CaseIdSource(Protocol):
    """The lookup port on ``Benchmark.case_ids``: where a Benchmark's table comes from.

    The inspect plugin implements it over the table committed in its package (D1), bound to
    the row's sealed ``case_digest`` and its excluded Sample ids.
    """

    @property
    def case_digest(self) -> str:
        """The Case Digest the Benchmark's Cases are sealed under."""
        ...

    @property
    def excluded_ids(self) -> frozenset[str]:
        """Dataset ids a Named Deviation dropped before the Cases were numbered."""
        ...

    def table(self) -> CaseIdTable | None:
        """The committed table, or None when none is committed yet."""
        ...


@dataclass(frozen=True, slots=True)
class HeldCaseIds:
    """What this Engine's prepared bundle holds for a Benchmark's table (OME-1821).

    ``raw`` is the bundle's ``case_ids.json`` bytes, or None when the bundle finished without
    one (its replay sent no ids, or they could not form a table).
    """

    raw: bytes | None


@runtime_checkable
class BundleCaseIdSource(CaseIdSource, Protocol):
    """A :class:`CaseIdSource` that can also read the prepared bundle an Engine holds.

    REGRESSION (PR #2327 review, finding 2; owner 2026-12-09): the Case Digest does not cover
    dataset ids, so a committed table with two ids swapped still matches the seal. An Engine
    that holds the Benchmark's bundle checks the committed table against the bundle's own,
    which this build made from the same replay as the Cases.
    INVARIANT: core reads no bundle itself; the plugin knows where its bundle lives.
    """

    def held_case_ids(self, assets_root: Path) -> HeldCaseIds | None:
        """The bundle's table under ``assets_root``, or None when no prepared bundle is held."""
        ...


class CaseIdRefusal(Exception):
    """A lookup the Engine refuses: ``status`` 409 (cannot map) or 422 (bad request)."""

    def __init__(self, status: Literal[409, 422], reason: str) -> None:
        super().__init__(reason)
        self.status: Literal[409, 422] = status
        self.reason: str = reason


def requested_dataset_ids(body: object) -> list[str]:
    """The ids of a ``{"dataset_ids": [...]}`` body: 1..cap distinct non-empty strings.

    WHY the selection cap (``MAX_SELECTED_CASE_IDS``): the mapping feeds a ``cases=`` run, which
    takes at most that many Case ids, so a longer list could never be run anyway.

    Raises:
        CaseIdRefusal: 422, naming what is wrong.
    """

    if not isinstance(body, dict) or set(cast(dict[str, Any], body)) != {"dataset_ids"}:
        raise CaseIdRefusal(422, 'the body must be {"dataset_ids": [<dataset id>, ...]}')
    ids: object = cast(dict[str, Any], body)["dataset_ids"]
    if not isinstance(ids, list):
        raise CaseIdRefusal(422, '"dataset_ids" must be a list of dataset ids')
    listed: list[object] = cast(list[object], ids)
    if not 1 <= len(listed) <= MAX_SELECTED_CASE_IDS:
        raise CaseIdRefusal(
            422, f'"dataset_ids" must hold 1 to {MAX_SELECTED_CASE_IDS} ids, got {len(listed)}'
        )
    if any(not isinstance(item, str) or not item for item in listed):
        raise CaseIdRefusal(422, '"dataset_ids" must hold only non-empty strings')
    texts: list[str] = cast(list[str], listed)
    if len(set(texts)) != len(texts):
        raise CaseIdRefusal(422, '"dataset_ids" lists an id twice')
    return texts


def map_dataset_ids(
    source: CaseIdSource, dataset_ids: Sequence[str], *, assets_root: Path | None = None
) -> list[CaseIdRow]:
    """Each requested id's row, in request order; every lookup refusal lives here.

    Stage 1 — the table: none committed, positional, repeated, unreadable, sealed for
              another Case Digest, or (``assets_root`` given and a prepared bundle held there)
              not the bundle's own table → 409 (nothing can be mapped truthfully).
    Stage 2 — the ids: every unknown id is named, an excluded one as excluded → 422.

    ``assets_root``: where this Engine holds prepared bundles, or None (the hosted control
    plane), which leaves the lookup on the committed table alone.

    Raises:
        CaseIdRefusal: 409 or 422 with a one-line reason.
    """

    # Stage 1
    table: CaseIdTable = _mappable_table(source)
    if assets_root is not None and isinstance(source, BundleCaseIdSource):
        _confirm_by_bundle(table, source.held_case_ids(assets_root))
    # Stage 2
    by_id: dict[str, CaseIdRow] = {row.dataset_id: row for row in table.rows}
    missing: list[str] = [item for item in dataset_ids if item not in by_id]
    if missing:
        raise CaseIdRefusal(422, _missing_reason(missing, source.excluded_ids))
    return [by_id[item] for item in dataset_ids]


def _mappable_table(source: CaseIdSource) -> CaseIdTable:
    """Stage 1 — the source's table, or a 409 naming why nothing can be mapped from it."""

    try:
        table: CaseIdTable | None = source.table()
    except ValueError as exc:
        raise CaseIdRefusal(409, f"the committed dataset-id table is unreadable: {exc}") from exc
    if table is None:
        raise CaseIdRefusal(409, "no dataset-id table for this Benchmark yet")
    if table.id_kind == "positional":
        raise CaseIdRefusal(
            409,
            "its dataset ids are positions (missing, or exactly 1..N), not the dataset's own "
            "ids; use Case ids",
        )
    if table.id_kind == "repeated":
        raise CaseIdRefusal(409, "its dataset repeats an id, so an id cannot name one Case")
    if table.case_digest != source.case_digest:
        # INVARIANT: a stale table never answers; the Cases it numbers may have moved.
        raise CaseIdRefusal(
            409,
            f"the dataset-id table was built for Case Digest {table.case_digest}, not this "
            f"Benchmark's {source.case_digest}",
        )
    return table


def _confirm_by_bundle(committed: CaseIdTable, held: HeldCaseIds | None) -> None:
    """Stage 1, on an Engine holding the bundle: refuse a committed table it disagrees with.

    WHY parsed tables, not bytes: equal tables written with other whitespace or key order (an
    editor's reformat of the committed file) must still serve; what matters is every row.
    INVARIANT: no reason echoes an id or the bundle's text, so the detail stays one short line.
    """

    if held is None:
        return
    if held.raw is None:
        raise CaseIdRefusal(
            409, "this build prepared no dataset-id table to confirm the committed one"
        )
    try:
        built: CaseIdTable = decode_case_ids(held.raw)
    except ValueError:
        raise CaseIdRefusal(409, "this build's dataset-id table is unreadable") from None
    if built != committed:
        raise CaseIdRefusal(
            409, "the committed dataset-id table differs from the one this build prepared"
        )


# WHY a bound: a request can list thousands of unknown ids, each of any length, and the 422
# detail must not grow with it. 10 ids as the selection route names; 64 characters as `/runs`
# cuts an echoed field name.
_SHOWN_IDS = 10
_SHOWN_ID_CHARS = 64


def _named(items: Sequence[str]) -> str:
    """The first ``_SHOWN_IDS`` ids, each cut to ``_SHOWN_ID_CHARS``, then ``and N more``."""

    shown: list[str] = [
        item if len(item) <= _SHOWN_ID_CHARS else item[:_SHOWN_ID_CHARS] + "\u2026"
        for item in items[:_SHOWN_IDS]
    ]
    text: str = ", ".join(shown)
    hidden: int = len(items) - _SHOWN_IDS
    return text if hidden <= 0 else f"{text} and {hidden} more"


def _missing_reason(missing: Sequence[str], excluded_ids: frozenset[str]) -> str:
    """Stage 2 — every id with no Case, unknown ones and excluded ones named apart (bounded)."""

    unknown: list[str] = [item for item in missing if item not in excluded_ids]
    excluded: list[str] = [item for item in missing if item in excluded_ids]
    reasons: list[str] = []
    if unknown:
        reasons.append(f"unknown dataset ids: {_named(unknown)}")
    if excluded:
        reasons.append(f"excluded from this Benchmark by a Named Deviation: {_named(excluded)}")
    return "; ".join(reasons)


def _is_hex64(value: object) -> bool:
    return isinstance(value, str) and _HEX64.fullmatch(value) is not None


__all__ = [
    "CASE_IDS_FILE",
    "CASE_IDS_MISMATCH_KEY",
    "CASE_IDS_SCHEMA",
    "CASE_PARITY",
    "ID_KINDS",
    "BundleCaseIdSource",
    "CaseIdRefusal",
    "CaseIdRow",
    "CaseIdSource",
    "CaseIdTable",
    "HeldCaseIds",
    "IdKind",
    "choice_order_sha256",
    "decode_case_ids",
    "encode_case_ids",
    "map_dataset_ids",
    "prompt_sha256",
    "requested_dataset_ids",
]

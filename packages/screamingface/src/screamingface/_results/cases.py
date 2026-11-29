"""Incremental result indexing and immutable, disk-backed case sequences."""

from __future__ import annotations

import errno
import json
import logging
import operator
import os
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, overload

import ijson
from ijson.common import ObjectBuilder

from screamingface._report_primitives import CaseId
from screamingface._results.index_integrity import (
    digest,
    matches,
    publish,
    reusable_contract,
)
from screamingface._results.result_contract import V1, V2, ResultContract, profile_stream
from screamingface._results.store import sync_directory
from screamingface._results.unicode_validation import validate_unicode
from screamingface.case_result import CaseResult, _bind_operation_graph
from screamingface.errors import ExecutionError

if TYPE_CHECKING:
    from screamingface.operation import OperationInfo


class DiskCases(Sequence[CaseResult]):
    """An index holds only paths and counts; no case is cached in memory."""

    def __init__(
        self,
        path: Path,
        count: int,
        gradeable: int | None = None,
        contract: ResultContract = V1,
    ) -> None:
        self.path = path.resolve()
        self._count = count
        self.gradeable = gradeable
        self.contract = contract
        self._operations: tuple[OperationInfo, ...] | None = None

    def bind_operations(self, operations: Sequence[OperationInfo]) -> None:
        """Give every Case this sequence decodes its Candidate's operation graph (OME-1289).

        WHY not bind each Case now: a saved Case decodes only when read (OME-1570), and a
        decoded Case is never cached, so the graph binds at each decode instead.
        """

        self._operations = tuple(operations)

    def _decode(self, body: str) -> CaseResult:
        case = _decode(body)
        if self._operations is not None:
            _bind_operation_graph(case, self._operations)
        return case

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)

    def __len__(self) -> int:
        return self._count

    @overload
    def __getitem__(self, index: int) -> CaseResult: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[CaseResult, ...]: ...

    def __getitem__(self, index: int | slice) -> CaseResult | tuple[CaseResult, ...]:
        if isinstance(index, slice):
            return tuple(self[i] for i in range(*index.indices(self._count)))
        position = operator.index(index)
        selected = position + self._count if position < 0 else position
        if not 0 <= selected < self._count:
            raise IndexError(index)
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM cases WHERE position=?", (selected,)).fetchone()
        if row is None:
            raise ExecutionError("Saved result index is incomplete; recover the run again")
        return self._decode(row[0])

    def __iter__(self) -> Iterator[CaseResult]:
        with closing(self._connect()) as db:
            for row in db.execute("SELECT body FROM cases ORDER BY position"):
                yield self._decode(row[0])

    def by_id(self, case_id: CaseId) -> CaseResult:
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM cases WHERE id=?", (json.dumps(case_id),)).fetchone()
        if row is None:
            raise KeyError(f"unknown Case id {case_id!r}")
        return self._decode(row[0])

    def failures(self):
        from screamingface._evaluation.results import _failure

        with closing(self._connect()) as db:
            compact = db.execute(
                "SELECT name FROM sqlite_master WHERE name='case_failures'"
            ).fetchone()
            query = (
                "SELECT body FROM case_failures ORDER BY position"
                if compact
                else "SELECT json_extract(body, '$.failures') FROM cases ORDER BY position"
            )
            for row in db.execute(query):
                yield from (_failure(value) for value in json.loads(row[0]))

    def identities(self) -> Iterator[CaseId]:
        # INVARIANT: navigation reads compact identity columns, never Case payloads.
        with closing(self._connect()) as db:
            for row in db.execute("SELECT id FROM cases ORDER BY position"):
                yield json.loads(row[0])

    def router_records(self) -> tuple[dict[str, object], ...]:
        if self.contract != V2:
            return ()
        with closing(self._connect()) as db:
            return tuple(
                {"router": binding, "revision": revision}
                for binding, revision in db.execute(
                    "SELECT binding,revision FROM router_records ORDER BY position"
                )
            )

    def __repr__(self) -> str:
        return f"DiskCases(count={self._count}, path={str(self.path)!r})"


def _decode(body: str) -> CaseResult:
    from screamingface._evaluation.results import _case_result

    return _case_result(json.loads(body))


def _value(events: Iterator[Any], first: tuple[str, Any]) -> Any:
    """Build one value; the caller splits the top-level cases array first."""
    builder = ObjectBuilder()
    event, value = first
    builder.event(event, value)
    depth = int(event in ("start_map", "start_array"))
    while depth:
        event, value = next(events)
        builder.event(event, value)
        depth += int(event in ("start_map", "start_array"))
        depth -= int(event in ("end_map", "end_array"))
    return builder.value


def _json(value: object) -> str:
    # WHY: ijson preserves arbitrary integers and parses fractional numbers as Decimal.
    # The existing decoder uses json.loads floats; match that public numeric behavior.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_number)


def _number(value: object) -> float:
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"Not JSON: {type(value).__name__}")


def _populate(source: Path, db: sqlite3.Connection) -> dict[str, object]:
    metadata: dict[str, object] = {}
    seen: set[str] = set()
    with source.open("rb") as stream:
        events = iter(ijson.basic_parse(stream))
        if next(events)[0] != "start_map":
            raise ValueError("result must be an object")
        for event, key in events:
            if event == "end_map":
                break
            if event != "map_key" or key in seen:
                raise ValueError("invalid or duplicate result field")
            seen.add(key)
            first = next(events)
            if key != "cases":
                metadata[key] = json.loads(_json(_value(events, first)))
                continue
            if first[0] != "start_array":
                raise ValueError("cases must be an array")
            gradeable = _insert_cases(events, db)
            db.execute("INSERT INTO case_stats VALUES (?)", (gradeable,))
        if next(events, None) is not None or "cases" not in seen:
            raise ValueError("invalid result JSON or missing cases")
    return metadata


def _insert_cases(events: Iterator[Any], db: sqlite3.Connection) -> int:
    from screamingface._evaluation.results import _case_result

    gradeable = 0
    for position, first in enumerate(events):
        if first[0] == "end_array":
            break
        body = _json(_value(events, first))
        raw = json.loads(body)
        case = _case_result(raw)
        if _written_router_key(raw):
            _create_router_table(db)
            for record in _case_router_records(case):
                db.execute(
                    "INSERT INTO router_records (binding,revision) VALUES (?,?)",
                    (record["router"], record["revision"]),
                )
        gradeable += int(case.grade is not None and case.grade.score is not None)
        db.execute("INSERT INTO cases VALUES (?,?,?)", (position, json.dumps(case.case_id), body))
        if case.failures:
            db.execute(
                "INSERT INTO case_failures VALUES (?,?)",
                (position, _json([failure.to_dict() for failure in case.failures])),
            )
    return gradeable


def _written_router_key(value: object) -> bool:
    if not isinstance(value, Mapping):
        return False
    groups = [value.get("operations")]
    attempts = value.get("attempts")
    if isinstance(attempts, list):
        groups.extend(
            attempt.get("operations") for attempt in attempts if isinstance(attempt, Mapping)
        )
    return any(
        isinstance(group, list)
        and any(isinstance(operation, Mapping) and "router" in operation for operation in group)
        for group in groups
    )


def _case_router_records(case: CaseResult) -> Iterator[Mapping[str, object]]:
    groups = [case.operations, *(attempt.operations for attempt in case.attempts or ())]
    for operations in groups:
        yield from (
            operation.router for operation in operations or () if operation.router is not None
        )


def _validate_router_metadata(
    metadata: Mapping[str, object], db: sqlite3.Connection, contract: ResultContract
) -> None:
    if contract != V2:
        return
    from screamingface._evaluation.router_definitions import (
        check_record_revisions,
        check_router_definitions,
    )

    rows = (
        check_router_definitions(metadata["router_definitions"], "router_definitions")
        if "router_definitions" in metadata
        else []
    )
    records = tuple(
        {"router": binding, "revision": revision}
        for binding, revision in db.execute(
            "SELECT binding,revision FROM router_records ORDER BY position"
        )
    )
    check_record_revisions(rows, records, "router_definitions")
    if not rows and not records:
        raise ExecutionError("Candidate result v2 must contain Router data")


def index_result(source: Path) -> tuple[dict[str, object], DiskCases]:
    """Publish an index only after the entire JSON has parsed and validated."""
    target = source.with_suffix(".sqlite3")
    source_digest = digest(source)
    # INVARIANT: raw results are authoritative; even readable altered indices are rebuilt.
    cached = _cached_index(target, source_digest)
    if cached is not None:
        # WHY: legacy receipts predate the surrogate check, so v1 preserves its existing
        # validation. An exact v2 receipt proves all raw rules already ran (F10).
        if cached[1].contract == V1:
            validate_unicode(source)
        return cached
    validate_unicode(source)
    try:
        with NamedTemporaryFile(dir=source.parent, prefix=".index-", delete=False) as handle:
            temporary = Path(handle.name)
    except OSError as exc:
        if exc.errno not in {errno.EACCES, errno.EPERM, errno.EROFS}:
            raise
        if _body_contract(source) == V2:
            raise
        verified = _readonly_index(source, target, source_digest)
        if verified is None:
            raise
        return verified
    try:
        contract = _build_index(source, temporary)
        _publish_index(source, temporary, target, source_digest, contract)
    finally:
        temporary.unlink(missing_ok=True)
    return _open_index(target, contract)


def _body_contract(source: Path) -> ResultContract:
    schema: object = V1
    try:
        with source.open("rb") as stream:
            events = iter(ijson.basic_parse(stream))
            if next(events)[0] != "start_map":
                raise ValueError("result must be an object")
            depth = 1
            root_key: object = None
            for event, value in events:
                if depth == 1 and event == "map_key":
                    root_key = value
                    continue
                if depth == 1 and root_key == "schema":
                    schema = value if event not in {"start_map", "start_array"} else None
                if depth == 1:
                    root_key = None
                depth += int(event in {"start_map", "start_array"})
                depth -= int(event in {"end_map", "end_array"})
    except (ijson.JSONError, StopIteration, ValueError) as exc:
        raise ExecutionError(f"Invalid result JSON: {exc}") from exc
    return _select_contract(schema)


def _select_contract(schema: object) -> ResultContract:
    if schema == V1:
        return V1
    if schema == V2:
        return V2
    raise ExecutionError("SF Engine Candidate result schema is unsupported")


def _table_exists(db: sqlite3.Connection, table: str) -> bool:
    return (
        db.execute("SELECT name FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None
    )


def _cached_index(target: Path, source_digest: str):
    contract = reusable_contract(target, source_digest)
    if contract is not None:
        try:
            return _open_index(target, contract)
        except (sqlite3.Error, ValueError, TypeError, IndexError):
            pass
    return None


def _readonly_index(source: Path, target: Path, source_digest: str):
    # WHY: old read-only caches need verification without writing to their saved directory.
    with NamedTemporaryFile(prefix=".sf-index-", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        _build_index(source, temporary)
        if digest(source) == source_digest and matches(temporary, target):
            return _open_index(target)
        return None
    finally:
        temporary.unlink(missing_ok=True)


def _build_index(source: Path, temporary: Path) -> ResultContract:
    try:
        with closing(sqlite3.connect(temporary)) as db:
            db.execute("PRAGMA cache_size=-2048")
            db.execute(
                "CREATE TABLE cases (position INTEGER PRIMARY KEY, id TEXT UNIQUE, body TEXT)"
            )
            _create_metadata_tables(db)
            metadata = _populate(source, db)
            contract = _select_contract(metadata.get("schema", V1))
            has_router = _table_exists(db, "router_records") or "router_definitions" in metadata
            if contract == V1 and has_router:
                raise ExecutionError("Candidate result v1 must not contain Router fields")
            if contract == V2:
                _create_router_table(db)
                with source.open("rb") as stream:
                    profile = profile_stream(stream)
                if profile.contract != V2:
                    raise ExecutionError("Candidate result contract changed while indexing")
            _validate_router_metadata(metadata, db, contract)
            db.execute("INSERT INTO metadata VALUES (?)", (_json(metadata),))
            db.commit()
            return contract

    except sqlite3.IntegrityError as exc:
        raise ExecutionError("duplicate Candidate Case Result id") from exc
    except (ijson.JSONError, StopIteration, ValueError) as exc:
        raise ExecutionError(f"Invalid result JSON: {exc}") from exc


def _publish_index(
    source: Path,
    temporary: Path,
    target: Path,
    source_digest: str,
    contract: ResultContract = V1,
) -> None:
    with temporary.open("rb") as handle:
        os.fsync(handle.fileno())
    if digest(source) != source_digest:
        raise ExecutionError("Result changed while indexing", code="result_integrity_mismatch")
    index_digest = digest(temporary)
    temporary.replace(target)
    sync_directory(target.parent)
    publish(target, source_digest, index_digest, contract)


def _open_index(path: Path, contract: ResultContract = V1) -> tuple[dict[str, object], DiskCases]:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        metadata = json.loads(db.execute("SELECT body FROM metadata").fetchone()[0])
        count = db.execute("SELECT count(*) FROM cases").fetchone()[0]
        stats = db.execute("SELECT name FROM sqlite_master WHERE name='case_stats'").fetchone()
        compact = db.execute("SELECT name FROM sqlite_master WHERE name='case_failures'").fetchone()
        router_records = db.execute(
            "SELECT name FROM sqlite_master WHERE name='router_records'"
        ).fetchone()
        if contract == V2 and (not stats or not compact or not router_records):
            raise ValueError("Saved v2 result index is incomplete")
        if stats:
            gradeable = db.execute("SELECT gradeable FROM case_stats").fetchone()[0]
        else:
            # WHY: upgrade existing validated indices without rebuilding or dropping results.
            gradeable = db.execute(
                "SELECT count(*) FROM cases WHERE json_type(body, '$.grade.score') "
                "IN ('integer', 'real')"
            ).fetchone()[0]
    if contract == V1 and (not stats or not compact):
        _save_stats(path, gradeable)
    return metadata, DiskCases(path, count, gradeable, contract)


def _save_stats(path: Path, gradeable: int) -> None:
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS case_stats (gradeable INTEGER NOT NULL)")
            if db.execute("SELECT count(*) FROM case_stats").fetchone()[0] == 0:
                db.execute("INSERT INTO case_stats VALUES (?)", (gradeable,))
            db.execute(
                "CREATE TABLE IF NOT EXISTS case_failures (position INTEGER PRIMARY KEY, body TEXT)"
            )
            db.execute(
                "INSERT OR IGNORE INTO case_failures "
                "SELECT position, json_extract(body, '$.failures') FROM cases "
                "WHERE json_array_length(body, '$.failures') > 0"
            )
    except sqlite3.Error:
        logging.getLogger(__name__).warning("Could not cache report coverage; using derived count")


def _create_metadata_tables(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE metadata (body TEXT)")
    db.execute("CREATE TABLE case_stats (gradeable INTEGER NOT NULL)")
    db.execute("CREATE TABLE case_failures (position INTEGER PRIMARY KEY, body TEXT)")


def _create_router_table(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS router_records "
        "(position INTEGER PRIMARY KEY, binding TEXT, revision TEXT)"
    )

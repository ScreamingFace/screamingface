"""Bind a rebuildable SQLite projection to both its raw source and published bytes."""

import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

from screamingface._results.result_contract import V1, V2, ResultContract
from screamingface._results.store import atomic_json


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reusable_contract(target: Path, source_digest: str) -> ResultContract | None:
    """The body's contract proven by one exact receipt and matching index metadata."""

    try:
        value = json.loads(target.with_suffix(".index.json").read_text())
        if not isinstance(value, dict) or type(value.get("version")) is not int:
            return None
        index_digest = digest(target)
        v1 = {
            "version": 1,
            "source_sha256": source_digest,
            "index_sha256": index_digest,
        }
        v2 = {
            "version": 2,
            "contract": V2,
            "source_sha256": source_digest,
            "index_sha256": index_digest,
        }
        contract = V1 if value == v1 else V2 if value == v2 else None
        if contract is not None and _stored_contract(target) != contract:
            contract = None
        if contract == V2 and not _has_tables(
            target, {"cases", "metadata", "case_stats", "case_failures", "router_records"}
        ):
            contract = None
        return contract
    except (OSError, sqlite3.Error, ValueError):
        # WHY: a missing or damaged derivative is rebuilt; raw integrity is checked upstream.
        return None


def reusable(target: Path, source_digest: str) -> bool:
    return reusable_contract(target, source_digest) is not None


def publish(
    target: Path,
    source_digest: str,
    index_digest: str,
    contract: ResultContract = V1,
) -> None:
    # INVARIANT: the receipt describes the temporary index that was actually built,
    # never a concurrently replaced target. Interrupted publication forces a rebuild.
    value: dict[str, object] = (
        {
            "version": 1,
            "source_sha256": source_digest,
            "index_sha256": index_digest,
        }
        if contract == V1
        else {
            "version": 2,
            "contract": V2,
            "source_sha256": source_digest,
            "index_sha256": index_digest,
        }
    )
    atomic_json(target.with_suffix(".index.json"), value)


def _stored_contract(target: Path) -> object:
    with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT body FROM metadata").fetchone()
    if row is None:
        return None
    value = json.loads(row[0])
    return value.get("schema") if isinstance(value, dict) else None


def _has_tables(target: Path, expected: set[str]) -> bool:
    with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        found = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    return expected <= found


def matches(expected: Path, target: Path) -> bool:
    """Compare read-only legacy projections with a freshly built disk projection."""
    try:
        with (
            closing(sqlite3.connect(expected)) as fresh,
            closing(sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)) as cached,
        ):
            fresh.execute("PRAGMA cache_size=-2048")
            cached.execute("PRAGMA cache_size=-2048")
            for table, columns, order in (
                ("cases", "position,id,body", "position"),
                ("metadata", "body", "rowid"),
                ("case_stats", "gradeable", "rowid"),
                ("case_failures", "position,body", "position"),
            ):
                exists = cached.execute(
                    "SELECT name FROM sqlite_master WHERE name=?", (table,)
                ).fetchone()
                if not exists and table in {"case_stats", "case_failures"}:
                    continue  # WHY: legacy readers derive these optional tables from cases.
                query = f"SELECT {columns} FROM {table} ORDER BY {order}"
                # INVARIANT: compare at most one row per index in memory, including bodies.
                if any(a != b for a, b in zip_longest(fresh.execute(query), cached.execute(query))):
                    return False
            return True
    except sqlite3.Error:
        return False

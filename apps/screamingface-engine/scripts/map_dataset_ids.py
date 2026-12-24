"""OME-1821: map dataset ids against a prepared bundle, and commit its dataset-id table.

    just engine map-dataset-ids --bundle <dir> --ids <file> [--answer-hash]   # from the root
    just engine map-dataset-ids --bundle <dir> --commit <key>
    uv run python scripts/map_dataset_ids.py ...                                # from the Engine

The owner's tool, never an API. ``<dir>`` is one Benchmark's prepared bundle (``uv run --extra
benchmarks python -m screamingface_engine.benchmarks.prepare --root <root> --bundle
inspect-<key>`` writes ``<root>/inspect-<key>/``), ``<file>`` holds one dataset id per line.

Mapping prints one line per id, tab-separated, in file order::

    <dataset id>  <Case id>  <prompt_sha256>  <choice_order_sha256 or ->  [<answer sha256>]

``--answer-hash`` adds the sha256 of the Case's answer key as compact JSON (``"B"`` → the
sha256 of the three bytes ``"B"``), read from the bundle's private ``targets/``. It is for the
owner only: the Engine never serves it.

``--commit <key>`` checks the bundle's ``case_ids.json`` (a v1 ``dataset`` table, built for
``<key>``, sealed for the Case Digest the row declares) and copies it, byte for byte, into
``src/screamingface_engine_inspect/case_ids/<key>.json``, the table the hosted lookup reads
(D1). It writes nothing else.

Exit status: 0 on success, 1 on any refusal (the reason goes to stderr).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_FILE,
    CaseIdRefusal,
    CaseIdRow,
    CaseIdTable,
    decode_case_ids,
    map_dataset_ids,
)

#: Where committed tables live; the plugin reads them with importlib.resources.
COMMITTED_DIR: Path = (
    Path(__file__).resolve().parents[1] / "src" / "screamingface_engine_inspect" / "case_ids"
)


class _BundleSource:
    """A ``CaseIdSource`` over the bundle's own table, sealed for the table's own digest."""

    def __init__(self, held: CaseIdTable) -> None:
        self.held: CaseIdTable = held

    @property
    def case_digest(self) -> str:
        return self.held.case_digest

    @property
    def excluded_ids(self) -> frozenset[str]:
        return frozenset()

    def table(self) -> CaseIdTable | None:
        return self.held


def row_case_digest(key: str) -> str | None:
    """The Case Digest the Case Preparation row ``key`` declares, or None for no such row."""

    # Lazy: only --commit needs the catalogue's declarations.
    from screamingface_engine_inspect.prepare import TASK_REPLAY_CASES

    spec = TASK_REPLAY_CASES.get(key)
    return None if spec is None else spec.case_digest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--bundle", type=Path, required=True, help="one prepared bundle dir")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--ids", type=Path, help="a file with one dataset id per line")
    action.add_argument("--commit", metavar="KEY", help="commit the bundle's table for KEY")
    parser.add_argument(
        "--answer-hash", action="store_true", help="with --ids: add the answer-key hash"
    )
    args = parser.parse_args(argv)
    try:
        table: CaseIdTable = _bundle_table(args.bundle)
        if args.commit is not None:
            _commit(args.bundle, table, args.commit)
            return 0
        _print_mapping(args.bundle, table, _read_ids(args.ids), answer_hash=args.answer_hash)
    except _Refused as exc:
        print(f"map-dataset-ids: {exc}", file=sys.stderr)
        return 1
    return 0


class _Refused(Exception):
    """A refusal the tool prints and exits 1 on."""


def _bundle_table(bundle: Path) -> CaseIdTable:
    path: Path = bundle / CASE_IDS_FILE
    if not path.is_file():
        raise _Refused(f"{path} does not exist; prepare the bundle with this Engine first")
    try:
        return decode_case_ids(path.read_bytes())
    except ValueError as exc:
        raise _Refused(f"{path}: {exc}") from exc


def _read_ids(path: Path) -> list[str]:
    lines: list[str] = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip()]


def _print_mapping(
    bundle: Path, table: CaseIdTable, dataset_ids: list[str], *, answer_hash: bool
) -> None:
    try:
        rows: list[CaseIdRow] = map_dataset_ids(_BundleSource(table), dataset_ids)
    except CaseIdRefusal as exc:
        raise _Refused(exc.reason) from exc
    for row in rows:
        fields: list[str] = [
            row.dataset_id,
            str(row.case_id),
            row.prompt_sha256,
            row.choice_order_sha256 or "-",
        ]
        if answer_hash:
            fields.append(_answer_sha256(bundle, row.case_id))
        print("\t".join(fields))


def _answer_sha256(bundle: Path, case_id: int) -> str:
    material: dict[str, Any] = json.loads(
        (bundle / "targets" / f"{case_id}.json").read_text(encoding="utf-8")
    )
    compact: str = json.dumps(material["target"], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


def _commit(bundle: Path, table: CaseIdTable, key: str) -> None:
    """Copy the bundle's table into the package, only when it is sealed for the row's digest."""

    if table.benchmark_key != key:
        raise _Refused(f"the bundle's table was built for {table.benchmark_key!r}, not {key!r}")
    if table.id_kind != "dataset":
        # WHY: a positional or repeated table maps nothing; the committed-table test rejects
        # it (tests/unit/inspect/test_committed_case_ids.py), so the command refuses it too.
        raise _Refused(f"the bundle's table maps no dataset ids (id_kind {table.id_kind!r})")
    declared: str | None = row_case_digest(key)
    if declared is None:
        raise _Refused(f"no Case Preparation row is named {key!r}")
    if table.case_digest != declared:
        # INVARIANT: a stale bundle never becomes the committed table.
        raise _Refused(
            f"the bundle's table is sealed for Case Digest {table.case_digest}, but row "
            f"{key!r} declares {declared}; re-prepare the bundle"
        )
    target: Path = COMMITTED_DIR / f"{key}.json"
    target.write_bytes((bundle / CASE_IDS_FILE).read_bytes())
    print(f"committed {len(table.rows)} rows ({table.id_kind}) to {target}")


if __name__ == "__main__":  # pragma: no cover - process entrypoint
    raise SystemExit(main())

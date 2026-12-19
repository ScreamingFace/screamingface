"""The committed dataset-id tables, as the lookup port core reads (OME-1821, D1).

FEATURE (OME-1821): ``POST /v1/benchmarks/{id}/case-ids`` runs on the control plane, which has
no benchmark assets, so the table it answers from is committed in this package:
``case_ids/<key>.json``, one per Benchmark, added when a researcher asks (SeqQA first). Local
mode and the hosted control plane read the same file.

INVARIANT: the table answers only for the Case Digest the row seals (``case_digest`` here);
core's ``map_dataset_ids`` refuses a table sealed for another one. Three stale guards keep it
current: the offline test ``test_committed_case_ids.py``, the image build's comparison in
``task_replay.prepare_replayed_cases`` (fails every build, owner 2026-12-09), and, on an Engine
that holds the bundle, the lookup's check against the bundle's own table (``held_case_ids``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from screamingface_engine.benchmarks.board_record import CASES_FILE
from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_FILE,
    CaseIdTable,
    HeldCaseIds,
    decode_case_ids,
)

#: The package holding the committed tables.
CASE_IDS_PACKAGE: str = "screamingface_engine_inspect.case_ids"


@cache
def committed_case_ids_bytes(key: str) -> bytes | None:
    """The committed table's bytes for Case Preparation row ``key``, or None when none is.

    WHY cached: the files ship inside the package and never change while it runs.
    """

    entry: Traversable = resources.files(CASE_IDS_PACKAGE).joinpath(f"{key}.json")
    return entry.read_bytes() if entry.is_file() else None


def committed_case_id_keys() -> tuple[str, ...]:
    """Every row key with a committed table, sorted."""

    return tuple(
        sorted(
            entry.name.removesuffix(".json")
            for entry in resources.files(CASE_IDS_PACKAGE).iterdir()
            if entry.is_file() and entry.name.endswith(".json")
        )
    )


@dataclass(frozen=True)
class CommittedCaseIds:
    """The ``BundleCaseIdSource`` of one Task-replay Benchmark: its committed table, its seal
    and the Sample ids its Named Deviation excluded (named as excluded by the lookup)."""

    key: str
    case_digest: str
    excluded_ids: frozenset[str] = field(default_factory=frozenset)

    def held_case_ids(self, assets_root: Path) -> HeldCaseIds | None:
        """The prepared bundle's own table under ``assets_root``, or None when none is held.

        A bundle is held only when finished (``cases.json`` is its completion marker), as the
        installer reads it; a SKIPPED or absent bundle leaves the committed table in charge.
        WHY not cached: local mode may re-prepare a bundle while the Engine runs.
        """

        bundle_id: str | None = _bundle_of(self.key)
        if bundle_id is None:
            return None
        bundle: Path = assets_root / bundle_id
        if not (bundle / CASES_FILE).is_file():
            return None
        table: Path = bundle / CASE_IDS_FILE
        return HeldCaseIds(table.read_bytes() if table.is_file() else None)

    def table(self) -> CaseIdTable | None:
        """The committed table, or None when this Benchmark has none yet.

        Raises:
            ValueError: the committed file is not a v1 table (the lookup answers 409).
        """

        return _committed_table(self.key)


def _bundle_of(key: str) -> str | None:
    """The asset bundle row ``key``'s installer serves (``inspect-<key>`` or the bare key), or
    None when no imported row has that key.

    WHY looked up, not a field: the installer already owns this name (``ASSET_BUNDLE_ID``), so
    the source asks the row rather than carrying a second copy that could drift.
    """

    # Lazy: the benchmarks module imports this one to build each row's source.
    from screamingface_engine_inspect.benchmarks import imported_benchmark  # noqa: PLC0415

    try:
        return imported_benchmark(key).benchmark.id
    except KeyError:
        return None


@cache
def _committed_table(key: str) -> CaseIdTable | None:
    """The decoded committed table, once per process (a lookup must not re-read 600 rows)."""

    raw: bytes | None = committed_case_ids_bytes(key)
    return None if raw is None else decode_case_ids(raw)


__all__ = [
    "CASE_IDS_PACKAGE",
    "CommittedCaseIds",
    "committed_case_id_keys",
    "committed_case_ids_bytes",
]

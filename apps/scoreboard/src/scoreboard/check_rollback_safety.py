"""Report stored data requiring compatible rollback readers and writers (OME-894, OME-1728).

FEATURE: OME-894 — a private board hides participants' submissions from each other. That privacy
lives in CODE that reads ``Benchmark.visibility``; the database only stores the column. Roll the
code back below the release that introduced the feature and the column survives untouched while
nothing reads it, so every private submission is served to anyone who asks.

WHY a preflight rather than a Helm hook: ``helm rollback`` executes the TARGET revision's hooks
(``execHook(targetRelease, release.HookPreRollback, ...)`` in Helm's ``pkg/action/rollback.go``).
The revision being rolled back TO is a pre-privacy one, and its stored manifest contains no such
hook, so no hook added to this chart can ever run in the dangerous direction. The chart cannot
guard this; an operator step can.

INVARIANT: read-only, and it never mutates ``visibility`` to make itself pass. Flipping a board to
public in order to clear the refusal is the leak, performed deliberately.

AIDEV-NOTE: the fail-closed procedure this points at lives in ``DEPLOYMENT.md`` under "Private
boards and rollback". Keep the two in step — this module is what operators run, that section is
what they do next.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version

from tortoise.expressions import Q

from .config import Settings
from .db import close_db, init_db
from .scores.models import Benchmark, Score, ScoreMetadataEvent

# INVARIANT: the same name migration 0030's reverse reads (test_migration_0030_reverse.py).
NOTES_OVERRIDE = "SCOREBOARD_0030_DROP_VARIANT_NOTES"
DEPLOYMENT_DOC = 'apps/scoreboard/DEPLOYMENT.md ("Private boards and rollback")'


@dataclass(frozen=True)
class PrivateBoard:
    benchmark_id: str
    display_name: str
    submissions: int


def running_version() -> str:
    """The package version doing the reporting, for diagnostics only.

    INVARIANT (OME-1027): this value is NOT a rollback floor. Both the base image that ignores
    ``Benchmark.visibility`` and the privacy-aware release package scoreboard 0.1.1. Only the
    recorded Helm revision plus the immutable runtime image digest identify a safe target.
    """
    try:
        return version("scoreboard")
    except PackageNotFoundError:  # pragma: no cover - only when run from an unbuilt tree
        return "unknown"


async def private_boards() -> list[PrivateBoard]:
    """Every private benchmark, with how many submissions a rollback would publish."""
    boards = await Benchmark.filter(visibility="private").order_by("id")
    return [
        PrivateBoard(
            benchmark_id=board.id,
            display_name=board.display_name,
            submissions=await Score.filter(benchmark_id=board.id).count(),
        )
        for board in boards
    ]


def _dropped_notes_line(count: int) -> str:
    return f"{count} stored variant note(s) will be dropped: {NOTES_OVERRIDE}=1 is set."


def format_verdict(
    boards: Sequence[PrivateBoard],
    *,
    running_version: str,
    withdrawn: int = 0,
    notes: int = 0,
    notes_dropped: int = 0,
) -> str:
    if not (boards or withdrawn or notes):
        safe = "SAFE: no private boards, withdrawn submissions or stored variant notes were found."
        if notes_dropped:
            # WHY: the operator set the override, so name what the downgrade drops (OME-1728).
            safe = "SAFE: no private boards or withdrawn submissions were found.\n" + (
                _dropped_notes_line(notes_dropped)
            )
        return safe

    lines: list[str] = []
    if boards:
        noun = "benchmark" if len(boards) == 1 else "benchmarks"
        lines.append(
            f"REFUSED: {len(boards)} private {noun} would be published by a rollback to "
            "privacy-blind code."
        )
        width = max(len(board.benchmark_id) for board in boards)
        for board in boards:
            lines.append(
                f"  {board.benchmark_id.ljust(width)}  {board.submissions} submissions"
                f"  ({board.display_name})"
            )
        lines.append("The target must enforce Benchmark.visibility on private boards.")
    if withdrawn:
        lines.append(
            f"REFUSED: {withdrawn} withdrawn submission(s) require withdrawal-aware readers and "
            "writers. Allow score ingestion only with cloudflare_headers and a verified identity "
            "gateway on every writer, or keep ingestion closed and drained."
        )
    if notes:
        lines.append(
            f"REFUSED: {notes} stored variant note(s) would be lost by a schema downgrade below "
            f"migration 0030, which refuses while any exist. Keep that schema, or set "
            f"{NOTES_OVERRIDE}=1 here and on the migration run to drop them."
        )
    if notes_dropped:
        lines.append(_dropped_notes_line(notes_dropped))
    lines += [
        "",
        f"Package version: {running_version} (diagnostic only; not a rollback floor).",
        "Verify each required capability against the target Helm revision and immutable image "
        "digest, and check its effective writer configuration.",
        f"Run the fail-closed procedure in {DEPLOYMENT_DOC} first.",
    ]
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        description=(
            "Count private boards, withdrawn submissions and stored variant notes. Exit 0 when "
            "all three counts are zero, 1 when any exists. Verify target image capabilities and "
            "writer authentication separately. Before measuring, close and drain note writes, "
            "and any board changes or withdrawals unsupported by the target. Keep incompatible "
            "write paths closed while it serves. See " + DEPLOYMENT_DOC + "."
        ),
    )


@dataclass(frozen=True)
class StoredConditions:
    """What the preflight counts. The verdict is built from these alone, never from row text."""

    boards: list[PrivateBoard]
    withdrawn: int
    notes: int
    # Notes the operator agreed to drop with the override; they no longer refuse the rollback.
    notes_dropped: int = 0

    @property
    def refused(self) -> bool:
        return bool(self.boards or self.withdrawn or self.notes)


async def stored_conditions() -> StoredConditions:
    """Count every stored condition that makes a rollback unsafe, on the open connection."""
    # The edit history keeps a cleared note's text, so a run with a note in it counts too. Each
    # event copies the run's note, so count runs, not event rows.
    noted = set(await Score.filter(variant_note__isnull=False).values_list("id", flat=True))
    noted |= set(
        await ScoreMetadataEvent.filter(
            Q(old_variant_note__isnull=False) | Q(new_variant_note__isnull=False)
        ).values_list("score_id", flat=True)
    )
    notes = len(noted)
    dropped = 0
    if os.environ.get(NOTES_OVERRIDE) == "1":
        # The operator agreed to drop the notes, the same rule as migration 0030's reverse.
        notes, dropped = 0, notes
    return StoredConditions(
        boards=await private_boards(),
        withdrawn=await Score.filter(withdrawn_at__isnull=False).count(),
        notes=notes,
        notes_dropped=dropped,
    )


async def _run() -> tuple[str, int]:
    settings = Settings()
    await init_db(settings.database_url)
    try:
        found = await stored_conditions()
    finally:
        await close_db()
    verdict = format_verdict(
        found.boards,
        running_version=running_version(),
        withdrawn=found.withdrawn,
        notes=found.notes,
        notes_dropped=found.notes_dropped,
    )
    return verdict, int(found.refused)


def main(argv: Sequence[str] | None = None) -> None:
    _build_parser().parse_args(argv)
    verdict, code = asyncio.run(_run())
    print(verdict)
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()

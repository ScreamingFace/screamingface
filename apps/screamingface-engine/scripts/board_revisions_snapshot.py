"""Read every Benchmark's revision list from the live leaderboard into a dated test fixture.

    uv run python scripts/board_revisions_snapshot.py [--board URL] [--date YYYY-MM-DD]

FEATURE: revision notes (OME-2001). ``previous_revisions`` on each Benchmark must equal the ids
the leaderboard lists for it, minus the current one;
``tests/unit/inspect/test_previous_revisions_match_board.py`` checks that against the newest
``tests/fixtures/board_revisions_<date>.json``. Run this when that test asks for a fresh
snapshot (a Benchmark moved twice since the last one, or a Benchmark newer than it moved), then
commit the new file beside the old ones.

What it does: one read-only GET for the Benchmark list, then one per Benchmark for its revision
list. Nothing is written to the board, no credential is sent, and no model is called. A
Benchmark whose list the board refuses (a private one) is recorded under ``not_listed``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

DEFAULT_BOARD: str = "https://leaderboard.screamingface.ai"
FIXTURES: Path = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
# WHY httpx and a named User-Agent: the board sits behind Cloudflare, which answered 403 to
# urllib's default User-Agent and then timed out urllib's requests where httpx and curl got a
# 200 in about a second (measured 2 Dec 2026).
_HEADERS: dict[str, str] = {"User-Agent": "screamingface-engine-fixture-refresh"}
_TIMEOUT_SECONDS: float = 30.0
_NOT_FOUND: int = 404
_CONNECT_RETRIES: int = 3
#: The board's answer for a private Benchmark's revision list (a 404 with this detail).
_PRIVATE_DETAIL: str = "Revisions are not available for a private benchmark"


class BoardReadError(RuntimeError):
    """The board could not be read, so no snapshot is written."""


def _get(client: httpx.Client, url: str) -> tuple[int, dict[str, Any]]:
    """GET one board URL and return (status, JSON body); an error status is returned, not raised."""

    try:
        response: httpx.Response = client.get(url)
        return response.status_code, response.json()
    except httpx.HTTPError as exc:
        raise BoardReadError(f"{url}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BoardReadError(f"{url}: the body is not JSON") from exc


def snapshot(board: str, taken_at: str) -> dict[str, Any]:
    """Build the fixture: each listed Benchmark → its current id and sorted previous ids.

    E.g. ``inspect-mmlu_pro`` → ``{"current": "4efebd6cc74c2dca", "previous":
    ["145edec84bfc2324"]}``. The previous ids are sorted by id: nothing reads their order.
    """

    # WHY retries: from a laptop the board's TLS handshake timed out on about one request in
    # three (2 Dec 2026); the transport retries a failed connection, never a received response.
    transport = httpx.HTTPTransport(retries=_CONNECT_RETRIES)
    with httpx.Client(headers=_HEADERS, timeout=_TIMEOUT_SECONDS, transport=transport) as client:
        return _read(client, board, taken_at)


def _read(client: httpx.Client, board: str, taken_at: str) -> dict[str, Any]:
    """Stage 1 reads the Benchmark list; stage 2 reads each revision list into the fixture."""

    # Stage 1 — the Benchmarks the board lists.
    status, listing = _get(client, f"{board}/v1/benchmarks")
    if status != 200:
        raise BoardReadError(f"{board}/v1/benchmarks: HTTP {status}")
    benchmarks: dict[str, dict[str, Any]] = {}
    not_listed: dict[str, str] = {}
    # Stage 2 — each Benchmark's revision list; a private one is recorded, not read.
    for row in listing["benchmarks"]:
        benchmark_id: str = row["id"]
        url: str = f"{board}/v1/leaderboard/{quote(benchmark_id, safe='')}/revisions"
        status, body = _get(client, url)
        if status == _NOT_FOUND and body.get("detail") == _PRIVATE_DETAIL:
            not_listed[benchmark_id] = "the board refuses the revision list of a private Benchmark"
            continue
        if status != 200:
            raise BoardReadError(f"{url}: HTTP {status}")
        revisions: list[dict[str, Any]] = body["revisions"]
        current: list[str] = [r["revision"] for r in revisions if r["current"]]
        if len(current) != 1:
            raise BoardReadError(f"{url}: expected one current revision, got {current}")
        benchmarks[benchmark_id] = {
            "current": current[0],
            "previous": sorted(r["revision"] for r in revisions if not r["current"]),
        }
    return {
        "taken_at": taken_at,
        "source": (
            f"{board}/v1/leaderboard/{{benchmark_id}}/revisions, one read-only GET per "
            f"Benchmark listed by {board}/v1/benchmarks"
        ),
        "not_listed": not_listed,
        "benchmarks": dict(sorted(benchmarks.items())),
    }


def main(argv: list[str]) -> int:
    """Write ``tests/fixtures/board_revisions_<date>.json`` and print its path."""

    parser = argparse.ArgumentParser(description="Snapshot the leaderboard's revision lists.")
    parser.add_argument("--board", default=DEFAULT_BOARD)
    parser.add_argument("--date", default=datetime.now(UTC).date().isoformat())
    parser.add_argument("--out-dir", type=Path, default=FIXTURES)
    args = parser.parse_args(argv)
    try:
        document: dict[str, Any] = snapshot(args.board.rstrip("/"), args.date)
    except BoardReadError as exc:
        print(f"board_revisions_snapshot: {exc}", file=sys.stderr)
        return 1
    path: Path = args.out_dir / f"board_revisions_{args.date}.json"
    path.write_text(json.dumps(document, indent=2) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

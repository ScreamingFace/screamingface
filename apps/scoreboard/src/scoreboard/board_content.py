"""Readable table content, derived only from the public leaderboard wire representation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import quote, urlencode

from .board_citation import citation_markup
from .board_compact import compact_parts
from .board_models import model_details
from .page_data import embed, fill, reveal, safe_url, score, text
from .routes.leaderboard import LeaderboardResponse


def _rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    community = [dict(row, external=False) for row in data["entries"]]
    imported = [
        dict(row, external=True, spec_id=row["model_name"], submitted_at=row["imported_at"])
        for row in data["baselines"]
        if row["ranking_eligible"] and row["model_name"].strip()
    ]
    # Match the browser comparator: JSON null scores are displayed as unknown and
    # participate in numeric sorting as zero, without hiding other readable rows.
    return sorted(community + imported, key=lambda row: -(row["score"] or 0))[:50]


def _date(value: str | None) -> str:
    if not value:
        return "—"
    stamp = datetime.fromisoformat(value).astimezone(UTC)
    return f'<time datetime="{text(value)}">{stamp:%b %d, %Y %H:%M} UTC</time>'


def _link(href: str, label: str, css: str = "") -> str:
    return f'<a class="{css}" href="{text(href)}">{text(label)}</a>'


def _authors(row: dict[str, Any]) -> str:
    metadata = row.get("authors_metadata") or {}
    result = []
    for author in row.get("authors") or []:
        details = metadata.get(author) or {}
        # Historical metadata can predate validation; match browser author fallbacks.
        url = safe_url(details.get("website"), allow_userinfo=False)
        full_name = details.get("full_name")
        label = full_name if isinstance(full_name, str) and full_name else author
        if result:
            result.append((", ", None))
        result.append((label, url))
    # WHY: credited authors can differ from the submitter; do not infer evaluation credit.
    return compact_parts(result, 20, "credit list") if result else "—"


def _cost(value: str | None) -> str:
    if value is None:
        return "—"
    # WHY float first: match the existing browser formatter's parseFloat/toFixed behavior.
    amount = Decimal.from_float(float(value))
    if amount == 0:
        label = "$0.00"
    elif amount < Decimal("0.0001"):
        label = "<$0.0001"
    elif Decimal("0.0001") <= amount < Decimal("0.01"):
        rounded = amount.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        label = "$0.01" if rounded >= Decimal("0.01") else f"${rounded:.4f}"
    else:
        label = f"${amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"
    return f'<span title="${text(value)}">{text(label)}</span>'


def _score_cell(row: dict[str, Any]) -> str:
    value = score(row["score"])
    graded = row.get("graded_questions")
    total = row["total_questions"]
    if graded is not None and graded < total:
        value += f'<span class="graded-line meta">{graded:,} / {total:,} graded</span>'
    return value


def _community_cells(row: dict[str, Any], benchmark_id: str) -> list[str]:
    href = "/spec.html?" + urlencode({"benchmark": benchmark_id, "spec": row["spec_id"]})
    name = compact_parts([(row["spec_id"], href)], 25, "submission name")
    if row.get("variant_note"):
        name += f'<span class="variant-note meta">{text(row["variant_note"])}</span>'
    return [
        "",
        name + model_details(row),
        text(", ".join(row["ran_with_providers"])) or "—",
        _authors(row),
        _score_cell(row),
        _cost(row.get("run_cost_usd")),
        _date(row["submitted_at"]),
        _link(href, "Details"),
    ]


def _comparison_note(row: dict[str, Any]) -> str:
    metadata = row.get("metadata") or {}
    note = metadata.get("comparison_note")
    if not isinstance(note, str) or not note.strip():
        comparison = metadata.get("comparison")
        note = comparison.get("prompt_note") if isinstance(comparison, dict) else None
    return note.strip() if isinstance(note, str) else ""


def _external_cells(row: dict[str, Any]) -> list[str]:
    url = safe_url(row.get("source_url"))
    name = (
        compact_parts([(row["spec_id"], None)], 25, "submission name")
        + '<span class="sr-only"> External result; not reproducible.</span>'
    )
    return [
        "",
        name,
        "—",
        "—",
        score(row["score"]),
        "—",
        _date(row.get("submitted_at")),
        _link(url, "Source ↗") if url else "—",
    ]


def _table_row(row: dict[str, Any], benchmark_id: str, rank: int) -> str:
    cells = _external_cells(row) if row["external"] else _community_cells(row, benchmark_id)
    classes = [
        "num",
        "col-mark",
        "cell-wrap col-submission",
        "",
        "col-authors",
        "num",
        "num",
        "",
        "col-run",
    ]
    cells.insert(0, str(rank))
    css = "external-result" if row["external"] else ""
    return (
        f'<tr class="{css}">'
        + "".join(
            f'<td class="{style}">{value} </td>'
            for style, value in zip(classes, cells, strict=True)
        )
        + "</tr>"
    )


def _comparison_notes(rows: list[dict[str, Any]]) -> str:
    groups: dict[str, list[str]] = {}
    for row in rows:
        if row["external"] and (note := _comparison_note(row)):
            groups.setdefault(note, []).append(row["spec_id"])
    if not groups:
        return ""
    return (
        '<summary>Comparison notes</summary><div class="external-comparison__content">'
        + "".join(
            '<div class="external-comparison__group">'
            f'<p class="external-comparison__models">{text(", ".join(names))}</p>'
            f"<p>{text(note)}</p></div>"
            for note, names in groups.items()
        )
        + "</div>"
    )


def leaderboard_page(
    markup: str,
    response: LeaderboardResponse,
    revision: str | None,
    *,
    revision_note: str | None = None,
) -> str:
    # INVARIANT: use actual public wire JSON, including identity masking and the
    # API's normalization of nonfinite stored scores to null. JSON-mode dumps alone
    # retain infinities and cannot safely be embedded in the page.
    data = json.loads(response.model_dump_json())
    board = data["benchmark"]
    citation = citation_markup((board.get("provenance") or {}).get("citation"))
    markup = fill(markup, "benchmark-citation", citation, hidden=not citation)
    rows = _rows(data)
    headings = [
        "Rank",
        "",
        "Submission",
        "Backends",
        "Credit",
        "Score",
        "Cost",
        "Added",
        "Run Locally",
    ]
    markup = fill(
        markup,
        "leaderboard-head",
        "<tr>" + "".join(f'<th scope="col">{heading}</th>' for heading in headings) + "</tr>",
    )
    markup = fill(
        markup,
        "leaderboard-body",
        "".join(_table_row(row, board["id"], rank) for rank, row in enumerate(rows, start=1)),
    )
    markup = reveal(markup, "leaderboard-wrap")
    if rows:
        # WHY: an unreadable score sorts as zero and can rank above a negative score.
        if any(row["score"] is None for row in rows):
            markup = fill(markup, "legend-rank", "Ranks are based on score.")
        markup = reveal(markup, "leaderboard-legend")
    markup = fill(
        markup, "leaderboard-status", "" if rows else "No results yet.", hidden=bool(rows)
    )
    markup = reveal(markup, "revision-selector")
    markup = fill(markup, "revision-static", text(board["revision"] or "All revisions"))
    note = revision_note.strip() if revision_note else ""
    markup = fill(
        markup,
        "revision-change-note",
        text("What changed: " + note) if note else "",
        hidden=not note,
    )
    notes = _comparison_notes(rows)
    markup = fill(markup, "external-comparison", notes, hidden=not bool(notes))
    # WHY: exact-key reuse must match encodeURIComponent, including its punctuation.
    ident = quote(board["id"], safe="~()*!.'")
    path = f"/v1/leaderboard/{ident}?top=50"
    if revision:
        path += "&revision=" + quote(revision, safe="~()*!.'")
    return embed(markup, path, data)

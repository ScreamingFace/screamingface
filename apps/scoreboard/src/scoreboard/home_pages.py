"""Request-time catalogue HTML with the same compact data used by the interactive page."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from .board_pages import NO_STORE, _available_store, board_path
from .page_data import embed, fill, score, text
from .scores.catalog import BenchmarkSummary
from .scores.homepage import homepage as read_homepage
from .scores.homepage_schemas import HomepageResponse

CATALOG_PATH = "/v1/homepage"
PAGE_SIZE = 9


def _card_facts(board: BenchmarkSummary) -> str:
    facts = []
    if board.case_count is not None:
        noun = "case" if board.case_count == 1 else "cases"
        facts.append(f'<span class="card-case-count">{board.case_count:,} {noun}</span>')
    labels = {"near_ceiling": "Near ceiling", "below_90": "Below 90%"}
    label = labels.get(board.score_status, "Not assessed")
    explanation = (
        "Requires an eligible reproducible score for the current registered revision "
        "and a supported metric with a maximum of 1."
        if board.score_status == "not_assessed"
        else "Based on the best reproducible score for the current revision. "
        "Near ceiling means at least 90% on a metric with a maximum of 1; "
        "below 90% means less than 90%."
    )
    facts.append(f'<span class="card-score-status" title="{text(explanation)}">{label}</span>')
    return '<div class="card-facts">' + "".join(facts) + "</div>"


def _card_score(value: float | None) -> str:
    # Keep six significant digits unless rounding would cross a score label boundary.
    formatted = score(value)
    if value is not None and value < 0.9 and formatted == "0.9":
        return "<0.9"
    if value is not None and value > 1 and formatted == "1":
        return ">1"
    return formatted


def _card(board: BenchmarkSummary) -> str:
    focus = f'<div class="card-focus">{text(board.focus)}</div>' if board.focus else ""
    desc = board.description or ""
    desc = desc if len(desc) <= 100 else desc[:100].rstrip() + "…"
    description = f'<div class="card-desc">{text(desc)}</div>' if desc else ""
    return (
        f'<a class="card" href="{text(board_path(board.id))}">'
        '<div class="card-head"><div class="card-title">'
        f"{text(board.display_name or board.id)}</div>"
        '<span class="card-go" aria-hidden="true">→</span></div>'
        f'{focus}{description}{_card_facts(board)}<div class="card-best">'
        '<span class="card-best-label">Best reproducible</span>'
        f'<span class="card-best-val mono">{text(_card_score(board.best_score))}</span></div></a>'
    )


def catalogue_page(markup: str, data: HomepageResponse) -> str:
    boards = data.benchmarks
    # board_path rejects dot segments. An accepted but unaddressable catalogue entry
    # must not hide every other board; exclude it before paging, not from API data.
    addressable = (board for board in boards if board.id not in {".", ".."})
    ordered = sorted(
        addressable, key=lambda b: (not b.fusion_leads, b.display_name.casefold(), b.id)
    )
    first = [board for board in ordered if board.best_score is not None][:PAGE_SIZE]
    first_ids = {board.id for board in first}
    rest = [board for board in ordered if board.id not in first_ids]
    markup = fill(markup, "benchmark-cards", "".join(_card(board) for board in first))
    markup = fill(
        markup, "benchmark-status", "" if first else "No scored benchmarks yet.", hidden=bool(first)
    )
    # WHY noscript: all public boards remain discoverable without the Show more control,
    # while the enhanced page keeps its nine-card paging and saved filter preference.
    continuation = (
        '<noscript><div class="cards" aria-label="More benchmarks">'
        + "".join(_card(board) for board in rest)
        + "</div></noscript>"
    )
    markup = markup.replace('<div class="cards-more">', continuation + '<div class="cards-more">')
    return embed(markup, CATALOG_PATH, data.model_dump(mode="json"))


def register_home_pages(app: FastAPI, portal_dir: Path) -> None:
    source = (portal_dir / "index.html").read_text(encoding="utf-8")

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
    async def homepage() -> HTMLResponse:
        try:
            with _available_store():
                data = await read_homepage()
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            # The public landing page remains available during database outages; its
            # existing script shows the fetch error and a later navigation can retry.
            return HTMLResponse(source, headers=NO_STORE)
        return HTMLResponse(catalogue_page(source, data), headers=NO_STORE)

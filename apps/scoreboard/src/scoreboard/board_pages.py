"""One indexable page per leaderboard, plus the sitemap and robots.txt that list them.

FEATURE: board pages. `portal/benchmark.html?id=<id>` is the same bytes for every board, so a
crawler or link-preview fetcher that runs no script sees one document with one title. These
routes give each public board its own address, `/benchmarks/<id>/`, and fill that board's name
and description into the same shell at request time, alongside the public result table.
The portal scripts enhance that content using the embedded initial response.

WHY a route and not generated files: the portal has no build step and must not gain one. The
shell stays a plain file; only the response differs.

INVARIANT: nothing here decides what is public. A board is described only when
`list_benchmark_summaries()` returns it, and that function owns the private-board filter and its
revalidation. A board it does not return is served as the untouched shell, exactly what
`benchmark.html?id=<id>` has always sent for it, so no board field or scored state leaves here.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode
from xml.sax.saxutils import escape as xml_escape

from asyncpg import CannotConnectNowError, PostgresConnectionError, TooManyConnectionsError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import TypeAdapter, ValidationError
from tortoise.exceptions import OperationalError

from .board_content import leaderboard_page
from .page_data import fill
from .routes.leaderboard import RevisionParam, get_leaderboard
from .scores.catalog import BenchmarkSummary, list_benchmark_summaries
from .scores.models import Benchmark, BenchmarkRevision

# WHY a constant: canonical and og:url must name the production host on every deployment, so a
# dev, staging or preview copy points search engines at production instead of at itself. The
# portal's own pages already hardcode this origin in og:url.
PUBLIC_ORIGIN = "https://leaderboard.screamingface.ai"
BOARD_FILE = "benchmark.html"
# WHY 70: results pages cut a title at roughly 60 to 70 characters. The brand comes last, so
# a cut costs the least useful part; past the limit the tagline goes instead.
TITLE_LIMIT = 70
TAGLINE = "models & fusions"
SCOPE = (
    "An open leaderboard for single models and fusions: ensembles, routers, cascades. "
    "Copy available recipes to rerun submitted results."
)
NOINDEX = '<meta name="robots" content="noindex,follow">'
NO_STORE = {"Cache-Control": "no-store"}
ROBOTS = f"User-agent: *\nAllow: /\n\nSitemap: {PUBLIC_ORIGIN}/sitemap.xml\n"

_RELATIVE_URL = re.compile(r'\b(href|src)="(?!/|#|https?:|data:|mailto:)([^"]+)"')
_TITLE = re.compile(r"(<title>)[^<]*(</title>)")
_HEADING = re.compile(r'(<h1 id="benchmark-name">)[^<]*(</h1>)')
_LEAD = re.compile(r'(<p class="lead" id="benchmark-desc">)[^<]*(</p>)')
_HEAD_END = re.compile(r"()(</head>)")
_META_KEYS = (
    "description",
    "og:title",
    "og:description",
    "twitter:title",
    "twitter:description",
)


def _meta(key: str) -> re.Pattern[str]:
    return re.compile(rf'(<meta (?:name|property)="{re.escape(key)}" content=")[^"]*(")')


_META = {key: _meta(key) for key in _META_KEYS}
_REVISION_INPUT = TypeAdapter(RevisionParam)


def _put(pattern: re.Pattern[str], value: str, markup: str) -> str:
    """Replace what `pattern` brackets with `value`, already escaped by the caller."""
    return pattern.sub(lambda match: match.group(1) + value + match.group(2), markup, count=1)


def board_path(benchmark_id: str) -> str:
    # INVARIANT: the id is one path segment. `safe=""` encodes "/" too, so an id can never add
    # a segment or, as "//host", turn a redirect target into another origin.
    if benchmark_id in {".", ".."}:
        raise HTTPException(status_code=404)
    return f"/benchmarks/{quote(benchmark_id, safe='')}/"


def board_title(name: str) -> str:
    full = f"{name} leaderboard: {TAGLINE} | ScreamingFace"
    return full if len(full) <= TITLE_LIMIT else f"{name} leaderboard | ScreamingFace"


def board_description(name: str, focus: str | None) -> str:
    # WHY no score, rank or leader: a search result keeps this text for days while a board's
    # lead changes within hours. It states what the board is, which stays true.
    subject = f"{name} leaderboard: {focus.rstrip('.')}." if focus else f"{name} leaderboard."
    return f"{subject} {SCOPE}"


@dataclass(frozen=True)
class BoardShell:
    """`benchmark.html` prepared for serving below `/benchmarks/<id>/`."""

    markup: str

    @classmethod
    def load(cls, portal_dir: Path) -> BoardShell:
        source = (portal_dir / BOARD_FILE).read_text(encoding="utf-8")
        # WHY: under /benchmarks/<id>/ a relative "main.js" would resolve to
        # /benchmarks/<id>/main.js. Rewritten in this copy only; the file on disk keeps its
        # relative URLs so it still opens from the filesystem.
        markup = _RELATIVE_URL.sub(r'\1="/\2"', source)
        for pattern in (_TITLE, _HEADING, _LEAD, _HEAD_END, *_META.values()):
            if len(pattern.findall(markup)) != 1:
                # WHY fail at startup: a shell edit that renames one of these would otherwise
                # drop that tag from every board page with nothing to show for it.
                raise RuntimeError(f"{BOARD_FILE} must match {pattern.pattern!r} exactly once")
        return cls(markup)

    def undescribed(self) -> str:
        """The shell with its generic head, kept out of the index."""
        return _put(_HEAD_END, f"  {NOINDEX}\n", self.markup)

    def describing(self, board: BenchmarkSummary, lead: str | None) -> str:
        name = board.display_name
        title = html.escape(board_title(name))
        description = html.escape(board_description(name, board.focus))
        url = html.escape(PUBLIC_ORIGIN + board_path(board.id))
        head = [
            f'<link rel="canonical" href="{url}">',
            f'<meta property="og:url" content="{url}">',
        ]
        if board.best_score is None:
            head.append(NOINDEX)
        markup = _put(_TITLE, title, self.markup)
        for key, pattern in _META.items():
            markup = _put(pattern, title if key.endswith("title") else description, markup)
        markup = _put(_HEADING, html.escape(name), markup)
        # WHY description alone: benchmark.js writes exactly this into the same node, so the
        # page reads the same before and after the script runs.
        markup = _put(_LEAD, html.escape(lead or ""), markup)
        return _put(_HEAD_END, "".join(f"  {tag}\n" for tag in head), markup)


def sitemap(boards: list[BenchmarkSummary]) -> str:
    paths = ["/", "/about.html"]
    paths += [board_path(board.id) for board in boards if board.best_score is not None]
    urls = "".join(
        f"  <url><loc>{xml_escape(PUBLIC_ORIGIN + path)}</loc></url>\n" for path in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n"
    )


@contextmanager
def _available_store() -> Iterator[None]:
    """Translate expected database failures, without masking rendering/programming errors."""
    try:
        yield
    except (
        OperationalError,
        OSError,
        PostgresConnectionError,
        CannotConnectNowError,
        TooManyConnectionsError,
    ) as exc:
        # WHY OSError: refused connections, DNS failures and timeouts can escape the driver
        # without an ORM wrapper. Keep this boundary around database reads only.
        raise HTTPException(status_code=503, detail="Store unavailable", headers=NO_STORE) from exc


async def _public_boards() -> list[BenchmarkSummary]:
    with _available_store():
        return await list_benchmark_summaries(include_imported=True)


def register_board_pages(app: FastAPI, portal_dir: Path) -> None:
    """Add the board routes. Call before the static mount, which would otherwise answer first."""
    _register_board_routes(app, BoardShell.load(portal_dir))
    _register_old_address(app, portal_dir / BOARD_FILE)
    _register_discovery(app)


def _register_board_routes(app: FastAPI, shell: BoardShell) -> None:
    @app.api_route("/benchmarks/{benchmark_id}/", methods=["GET", "HEAD"], include_in_schema=False)
    async def board_page(benchmark_id: str, request: Request) -> HTMLResponse:
        # WHY: page links follow URLSearchParams, not the stricter JSON API validation.
        # Empty means Latest; unknown values retain HTML and the client's recovery path.
        revision = (
            next(
                (value for key, value in request.query_params.multi_items() if key == "revision"),
                None,
            )
            or None
        )
        boards = await _public_boards()
        board = next((item for item in boards if item.id == benchmark_id), None)
        if board is not None:
            return await _populated_board(shell, board, request, revision)
        with _available_store():
            exists = await Benchmark.exists(id=benchmark_id)
        if exists:
            return HTMLResponse(shell.undescribed(), headers=NO_STORE)
        raise HTTPException(status_code=404)

    @app.api_route("/benchmarks/{benchmark_id}", methods=["GET", "HEAD"], include_in_schema=False)
    async def board_page_without_slash(benchmark_id: str, request: Request) -> RedirectResponse:
        target = board_path(benchmark_id)
        if request.url.query:
            target += "?" + request.url.query
        return RedirectResponse(target, status_code=301)


def _page_revision(revision: str | None) -> str | None:
    # WHY: use the API's bounds before an ORM lookup, but recover with HTML rather than
    # replacing the page with validation JSON. Tortoise validates filter values too.
    try:
        return _REVISION_INPUT.validate_python(revision)
    except ValidationError as exc:
        raise HTTPException(status_code=404, detail="Unknown revision") from exc


async def _populated_board(
    shell: BoardShell, board: BenchmarkSummary, request: Request, revision: str | None
) -> HTMLResponse:
    try:
        revision = _page_revision(revision)
        with _available_store():
            # WHY: read prose before get_leaderboard's final privacy check. Use its returned
            # revision below, since a concurrent deploy may change what Latest means.
            notes = dict(
                await BenchmarkRevision.filter(benchmark_id=board.id).values_list(
                    "revision", "note"
                )
            )
            result = await get_leaderboard(board.id, request, Response(), None, revision=revision)
    except HTTPException as exc:
        if exc.status_code != 404 or not revision:
            raise
        latest = f'<a href="{html.escape(board_path(board.id))}">View latest results</a>'
        return HTMLResponse(
            fill(shell.undescribed(), "leaderboard-status", latest), headers=NO_STORE
        )
    # INVARIANT: get_leaderboard sets scoped_to_caller on EVERY private response, including
    # a mid-read privacy change. Use that result; no await may follow it before HTML is sent.
    if result.scoped_to_caller:
        return HTMLResponse(shell.undescribed(), headers=NO_STORE)
    markup = leaderboard_page(
        shell.describing(board, result.benchmark.description),
        result,
        revision,
        revision_note=notes.get(result.benchmark.revision),
    )
    return HTMLResponse(markup, headers=NO_STORE)


def _register_old_address(app: FastAPI, board_file: Path) -> None:
    @app.api_route(f"/{BOARD_FILE}", methods=["GET", "HEAD"], include_in_schema=False)
    async def old_board_address(request: Request) -> Response:
        params = parse_qsl(request.url.query, keep_blank_values=True)
        benchmark_id = next((value for key, value in params if key == "id"), "")
        if not benchmark_id:
            # INVARIANT: without an id this is the static file, byte for byte.
            return FileResponse(
                board_file, media_type="text/html", headers={"X-Robots-Tag": "noindex,follow"}
            )
        rest = urlencode([(key, value) for key, value in params if key != "id"])
        target = board_path(benchmark_id) + (f"?{rest}" if rest else "")
        return RedirectResponse(target, status_code=301)


def _register_discovery(app: FastAPI) -> None:
    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
    async def sitemap_xml() -> Response:
        boards = await _public_boards()
        return Response(sitemap(boards), media_type="application/xml", headers=NO_STORE)

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def robots_txt() -> Response:
        return Response(ROBOTS, media_type="text/plain")

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from tortoise.transactions import in_transaction

from .config import Settings
from .db import DEFAULT_CONNECTION, close_db, init_db
from .logs import configure as configure_logging
from .scores.revisions import (
    record_revision_notes,
    unnoted_current_revision,
    usable_revision_note,
)
from .scores.schemas import (
    SATURATION_VERDICTS,
    BenchmarkSchema,
    OverviewSchema,
    ProvenanceSchema,
    Visibility,
)
from .scores.store import ScoreStore

SEED_BENCHMARKS_ENV = "SCOREBOARD_SEED_BENCHMARKS_JSON"
# FEATURE: benchmark descriptions on the leaderboard (OME-904). The Engine's benchmark
# definitions are the ONLY place a benchmark's prose is written; this deployment names which
# Engine to ask, and nothing else. A values override can therefore change the Engine consulted
# but can no longer carry, alter, or omit the text itself.
ENGINE_URL_ENV = "SCOREBOARD_SEED_ENGINE_URL"
_CATALOG_PATH = "/v1/benchmarks"
# The catalogue is a small static document behind an ETag; a deploy hook should not hang on it.
_FETCH_TIMEOUT_SECONDS = 15.0
# WHY retry at all: an unreachable Engine is survivable and exits zero, which means Kubernetes
# never retries this Job — `backoffLimit` only fires on a non-zero exit. A Helm upgrade that
# rolls Scoreboard and Engine together can land this single GET inside the Engine's restart
# window, and without an in-process retry that release's benchmark changes silently miss the
# board until somebody deploys again.
_FETCH_ATTEMPTS = 3
_RETRY_DELAY_SECONDS = 2.0
# WHY 64: the width of a revision id column (`BenchmarkRevision.revision`); a longer key cannot
# name a revision this board holds (OME-2001).
_REVISION_LENGTH = 64


class EngineCatalogUnavailable(RuntimeError):
    """The Engine benchmark catalogue could not be read.

    INVARIANT: every transport, status, and payload failure surfaces as this one type. No
    `httpx` or `json` exception escapes this module, so a deploy log names the thing that
    failed rather than leaking a library's internals.
    """


class SeedBenchmark(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    dataset_url: str | None = None
    # INVARIANT: must match the Engine benchmark's computed REVISION exactly — a submission
    # carries the Engine's value, and the two are compared for comparability (OME-775).
    # Optional because the retained legacy demo entries have no Engine revision.
    revision: str | None = Field(default=None, max_length=64)
    # OME-894: `private` keeps a benchmark listed in the catalogue but scopes every score-bearing
    # read path to the caller.
    # INVARIANT: None means "not stated in configuration", NOT "public". An omitted key must leave
    # a live board's visibility alone — writing "public" here would let a routine deploy un-private
    # a running challenge, which is exactly what happened before this was found in review.
    visibility: Visibility | None = None
    # Short editorial line for the portal catalogue's "Focus" column (OME-874). Optional: it is
    # copy someone writes, not a value the Engine derives.
    focus: str | None = Field(default=None, max_length=120)
    # OME-1056: how many cases the Engine benchmark defines, used to keep partial runs out of the
    # ranking.
    # INVARIANT: Engine-owned, exactly like `revision`. A row that DECLARES it in deployment
    # configuration is refused by `_classify_configured`, because a hand-written entry claiming
    # `case_count: 1` would re-open the hole from the other side — every one-case run would then
    # rank as complete. It reaches this model only via `_CatalogEntry.as_seed`.
    case_count: int | None = Field(default=None, ge=1)
    # OME-1455: the Benchmark Provenance block (paper, authors, citation, inspect porters, links,
    # licence, baseline, frontier score, notebook) and the derived saturation verdict.
    # INVARIANT: Engine-owned, exactly like `case_count` — refused from deployment configuration
    # by `_classify_configured`; they reach this model only via `_CatalogEntry.as_seed`. The block
    # is a copy stored whole (one JSON column, spec §4.1); the verdict has its own column because
    # it is the one value a catalogue page will sort on.
    provenance: dict[str, Any] | None = None
    saturation: str | None = Field(default=None, max_length=16)
    # OME-2001: one short note per revision id, what changed in that revision.
    # INVARIANT: Engine-owned, exactly like `revision` — refused from deployment configuration
    # by `_classify_configured`; it reaches this model only via `_CatalogEntry.as_seed`.
    revision_notes: dict[str, str] = Field(default_factory=dict)
    # OME-2159: the Benchmark Overview (summary, sections, and an optional caveat, facts, answer
    # format and canary).
    # INVARIANT: Engine-owned, exactly like `case_count` — refused from deployment configuration
    # by `_classify_configured`; it reaches this model only via `_CatalogEntry.as_seed`. The
    # block is a copy stored whole (one JSON column, like `provenance`).
    overview: dict[str, Any] | None = None


class _CatalogEntry(BaseModel):
    """One benchmark as the Engine publishes it at ``GET /v1/benchmarks``.

    AIDEV-NOTE: this is one half of a cross-app contract that no single test can run, because
    the two apps have separate virtualenvs and neither may import the other. The producer half
    is pinned by ``test_the_catalog_keeps_the_field_names_the_leaderboard_seeds_from`` in
    apps/screamingface-engine — rename a field here or there and BOTH must change together, in
    one pull request. ``tests/fixtures/engine_catalog.json`` is a recorded real response that
    keeps this side honest between such changes.

    AIDEV-NOTE: ``extra="ignore"`` deliberately, opposite to :class:`SeedBenchmark`'s
    ``extra="forbid"``. A configured entry is written by hand here, so a typo must fail the
    deploy; the catalogue is written by another service that will keep growing fields
    (``href``, ``check_surface``, whatever comes next), and a board that
    refuses to seed because the Engine added a field is a board that breaks on someone else's
    release. Read the fields the board displays; ignore the rest.
    """

    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    # WHY optional here while the Engine requires it: rejecting an entry costs the benchmark
    # its whole ROW — no board entry, and a submission against it refused — which is a far
    # bigger failure than a row that reads plain (owner decision, 2026-08-20). The Engine
    # already refuses to define a benchmark without a description, so requiring it again here
    # buys nothing and can only turn missing text into a missing benchmark. Require it where
    # it is written; tolerate it where it is read.
    #
    # INVARIANT: blank normalizes to None, never to a placeholder sentence. The reader-facing
    # wording lives in the client that renders it (`leaderboard_view.py` prints "No description
    # published." for an absent one) — prose written into this database could never be told
    # apart from prose an author actually wrote.
    description: str | None = None
    revision: str = Field(min_length=1, max_length=64)
    focus: str | None = Field(default=None, max_length=120)
    dataset_url: str | None = None
    # OME-1056: the Engine has always published this and the board discarded it via
    # `extra="ignore"`, which is why a one-case run could rank as though it were complete.
    # Optional for the same reason `description` is: a catalogue that omits it costs the board
    # its ranking filter, not the benchmark its row.
    case_count: int | None = None
    # OME-1455: the verdict is always served; the provenance keys are served flat and
    # present-only, so the whole entry is read a second time as the block (`_block_of`).
    saturation: str | None = None
    # OME-2001: the Engine serves this always, `{}` when a Benchmark has no notes; an Engine
    # from before notes sends no key, and the board then stores nothing.
    revision_notes: dict[str, str] = Field(default_factory=dict)
    # OME-2159: the Engine serves the Benchmark Overview nested under this one key, and only
    # for a Benchmark that declares one. Held here already cleaned (see the validator below).
    overview: dict[str, Any] | None = None

    @field_validator("overview", mode="before")
    @classmethod
    def _unusable_overview_is_absent(cls, value: object) -> dict[str, Any] | None:
        """Keep the usable parts of the block; an unusable block costs itself, never the row.

        INVARIANT: Engine-owned, exactly like `case_count`, so the same tolerance applies: a
        Benchmark must not leave the board because another service wrote a bad block.
        `OverviewSchema.from_stored` ignores an unknown key, drops a bad optional part, and
        answers None when the summary or every section is unusable; the page then shows the
        plain description. None, not {}, for the same reason as the provenance block.
        """

        block: OverviewSchema | None = OverviewSchema.from_stored(value)
        return block.model_dump(exclude_none=True) if block is not None else None

    @field_validator("revision_notes", mode="before")
    @classmethod
    def _unusable_notes_are_absent(cls, value: object) -> dict[str, str]:
        """Keep each usable note; a bad note costs itself, a bad object costs the notes.

        Never the row (the `case_count` rule): a Benchmark must not leave the board because
        another service wrote one bad note. A key longer than the revision column cannot name
        a revision this board holds, so its note is dropped too. So is a key holding a NUL
        character: PostgreSQL refuses NUL in a text parameter, so the lookup of that one key
        would abort the whole seed transaction.
        """

        if not isinstance(value, dict):
            return {}
        notes: dict[str, str] = {}
        for revision, raw in value.items():
            note: str | None = usable_revision_note(raw)
            names_a_revision: bool = (
                isinstance(revision, str)
                and 0 < len(revision) <= _REVISION_LENGTH
                and "\x00" not in revision
            )
            if names_a_revision and note:
                notes[revision] = note
        return notes

    @field_validator("saturation", mode="before")
    @classmethod
    def _unusable_verdict_is_absent(cls, value: object) -> str | None:
        """Anything but a verdict word costs the field, never the row (the case_count rule).

        WHY the closed vocabulary and not "any short string": the page will group on this
        column, so "Saturated" or "plateaued" stored verbatim would be a group of one that
        no filter names. Null means "this board holds no verdict", which is honest.
        """

        return value if isinstance(value, str) and value in SATURATION_VERDICTS else None

    @field_validator("case_count", mode="before")
    @classmethod
    def _unusable_count_is_absent(cls, value: object) -> int | None:
        """Normalise anything that is not a usable count to None, never reject the entry.

        WHY not `ge=1` here, while `SeedBenchmark` keeps it: this class's doctrine is "require it
        where it is WRITTEN; tolerate it where it is READ". `ge=1` on the catalogue turned a
        previously-discarded field into a whole-entry rejection, so a published `case_count: 0` —
        a benchmark whose dataset failed to load — costs the benchmark its ROW: a new board is
        never created and an existing board's text stops refreshing, while the deploy exits 0.
        The field's own comment two lines up already promised the milder outcome.

        Tolerant of the TYPE as well as the value, because the failure being guarded is another
        service changing a field this board does not own: `{"total": 541}` and `"541"` must both
        cost the ranking filter, not the row. `bool` is rejected explicitly — it subclasses `int`,
        so `True` would otherwise arrive as a case count of 1 (OME-1056).
        """
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return None
        return value

    @field_validator("description", "focus", mode="after")
    @classmethod
    def _blank_is_absent(cls, value: str | None) -> str | None:
        """Treat whitespace-only display text as absent, so the client's fallback renders."""

        return value if value is not None and value.strip() else None

    def as_seed(self) -> SeedBenchmark:
        # The Engine calls it `title`; this board's column is `display_name`. One mapping site.
        return SeedBenchmark(
            id=self.id,
            display_name=self.title,
            description=self.description,
            dataset_url=self.dataset_url,
            revision=self.revision,
            focus=self.focus,
            case_count=self.case_count,
            provenance=self.provenance,
            saturation=self.saturation,
            revision_notes=self.revision_notes,
            overview=self.overview,
        )

    # OME-1455: the Engine serves the provenance keys FLAT beside `title`, present-only. They
    # are cut into one block before field validation, because `extra="ignore"` would drop
    # them first; a `provenance` key the Engine never sends is set here, never read.
    provenance: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _cut_the_provenance_block(cls, data: object) -> object:
        if isinstance(data, dict):
            return {**data, "provenance": _block_of(data)}
        return data


def _block_of(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Cut the provenance block out of one raw catalogue entry.

    A malformed value costs its own key, never the row: the response schema reads it key by
    key (`ProvenanceSchema.from_stored`) so one bad score object leaves the paper link
    standing. None, not {}, when the Engine sent nothing: an empty block would read as
    "checked, none".

    AIDEV-NOTE: the other half of a cross-app contract. The Engine's
    ``test_every_served_provenance_key_is_a_field_the_scoreboard_seeds`` parses
    `ProvenanceSchema` by name and asserts every key it serves is a field there — add a field
    there, add it to the schema, one pull request. The schema ignores unknown keys for the same
    reason as `_CatalogEntry`: a newer Engine must never break an older board's seed.
    """

    block: ProvenanceSchema | None = ProvenanceSchema.from_stored(raw)
    return block.model_dump(exclude_none=True) if block is not None else None


class _Catalog(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: list[object]


@dataclass(slots=True)
class CatalogRead:
    """One catalogue response, split into what this board can use and what it cannot."""

    rows: list[SeedBenchmark] = field(default_factory=list)
    """Entries this board can register, in the Engine's own order."""

    rejected: list[str] = field(default_factory=list)
    """Entries the board could not read — reported rather than silently dropped."""


@dataclass(slots=True)
class SeedReport:
    """What one seeding pass did, in the terms the deploy log and its exit code need."""

    seeded: list[BenchmarkSchema] = field(default_factory=list)
    """Rows written this pass, Engine-published first."""

    shadowed: list[str] = field(default_factory=list)
    """Configured ids the Engine also publishes; the configured copy was ignored."""

    refused: list[str] = field(default_factory=list)
    """Configured ids not written at all, because writing them could undo an Engine seed."""

    revisibled: list[str] = field(default_factory=list)
    """Existing ids whose deployment-owned visibility was applied without seeding their text.

    OME-894: visibility does not depend on the Engine answering, so it is applied even when the
    row was shadowed or refused for text purposes.
    """

    rejected: list[str] = field(default_factory=list)
    """Catalogue entries the board could not read."""

    engine_error: str | None = None
    """Why the catalogue could not be read, when it could not."""

    bootstrap_failed: bool = False
    """The catalogue was unreadable AND this board has never been seeded from one."""

    unnoted: list[str] = field(default_factory=list)
    """Public benchmarks whose current revision has older ones on the board but no note (OME-2001).

    A reader who switches to an older revision cannot tell what changed. Reported, never fatal:
    a missing line of prose must not stop a deploy.
    """


def fetch_engine_benchmarks(
    engine_url: str,
    *,
    client: httpx.Client | None = None,
    attempts: int = _FETCH_ATTEMPTS,
    retry_delay: float = _RETRY_DELAY_SECONDS,
) -> CatalogRead:
    """Read the Engine's benchmark catalogue and return it as rows this board can register.

    Think of it as copying a menu from the kitchen that cooks the food, rather than retyping it
    at the front desk: the Engine defines each benchmark and writes the words describing it,
    and this function carries those words across unchanged.

    Stage 1 — address the catalogue: ``{engine_url}/v1/benchmarks``. Public and read-only, so
    the seed job holds no Engine credential.
    Stage 2 — fetch it, following redirects, retrying only what a retry can fix: a transport
    failure or a 5xx. A 4xx will not become a 200 by asking again, and neither will a mangled
    body, so both fail immediately.
    Stage 3 — read the envelope, then each entry INDEPENDENTLY. One unusable entry is reported
    and skipped; it does not reject its siblings. Refusing the batch would mean every untouched
    benchmark silently keeps its old text because one of them outgrew a column.
    Stage 4 — map each usable entry onto a seed row, renaming ``title`` to ``display_name``.

    Worked example: a catalogue of two entries where DRACO carries a 200-character focus line
    (the board stores 120) returns ``rows=[ifeval]`` and ``rejected=["draco"]`` — IFEval's text
    still refreshes, and DRACO's problem is named in the deploy log rather than swallowed.

    Args:
        engine_url: origin of the Engine to ask, with or without a trailing slash.
        client: an HTTP client to use instead of opening one — the injection seam the tests
            drive; production passes nothing and gets a timeout-bounded client.
        attempts: how many times to ask before calling the Engine unreachable.
        retry_delay: seconds to wait between attempts.

    Returns:
        A :class:`CatalogRead` holding the usable rows and the ids of any unusable entries.

    Raises:
        EngineCatalogUnavailable: the catalogue could not be reached, answered an error status,
            or was not a readable catalogue document at all.

    AIDEV-NOTE: this is SYNCHRONOUS on purpose and blocks its caller — `httpx.Client` plus
    `time.sleep`, up to roughly 49s worst case (3 attempts x 15s timeout + 2 x 2s backoff).
    That is harmless in the one-shot seed Job it was written for, where nothing else shares the
    event loop, but `seed_from_sources` is `async` and could tempt a caller into running this
    from a live server. Do not: convert to `httpx.AsyncClient` first.
    """

    url = engine_url.rstrip("/") + _CATALOG_PATH
    http = client if client is not None else httpx.Client(timeout=_FETCH_TIMEOUT_SECONDS)
    try:
        payload = _read_catalog(http, url, attempts=attempts, retry_delay=retry_delay)
    finally:
        if client is None:
            http.close()

    try:
        entries = _Catalog.model_validate(payload).data
    except ValidationError as exc:
        raise EngineCatalogUnavailable(f"{url} answered an unreadable catalog: {exc}") from exc

    read = CatalogRead()
    for position, entry in enumerate(entries):
        try:
            read.rows.append(_CatalogEntry.model_validate(entry).as_seed())
        except ValidationError:
            read.rejected.append(_entry_label(entry, position))
    return read


def _unreadable_body(url: str, response: httpx.Response, exc: Exception) -> str:
    """Explain a 200 that is not JSON, naming the cause an operator is most likely hitting.

    WHY this is worth a function: the obvious address to put in ``engineUrl`` is the Engine's
    PUBLIC hostname, and that host sits behind Cloudflare Access, which answers **200 with an
    HTML sign-in page**. Every layer below then behaves correctly — the status check passes,
    the parse fails, the failure is survivable, the job exits zero — and the feature is
    silently off. This message is the only thing between an operator and a long afternoon.
    """

    content_type = response.headers.get("content-type", "unknown")
    detail = f"{url} answered content-type {content_type} instead of JSON ({exc})"
    if "html" in content_type.lower():
        return (
            f"{detail}. A public hostname behind an authentication proxy answers 200 with a "
            "sign-in page: engineUrl must name the in-cluster Engine address, not the public one."
        )
    return detail


def _entry_label(entry: object, position: int) -> str:
    """Name an unusable entry the way a human reading the deploy log would look for it."""

    if isinstance(entry, dict):
        identifier = entry.get("id")
        if isinstance(identifier, str) and identifier:
            return identifier
    return f"entry #{position}"


def _read_catalog(
    http: httpx.Client,
    url: str,
    *,
    attempts: int,
    retry_delay: float,
) -> object:
    """Fetch and decode the catalogue document, retrying only what a retry can fix."""

    unreachable: EngineCatalogUnavailable | None = None
    for attempt in range(1, max(attempts, 1) + 1):
        try:
            # WHY follow_redirects: httpx defaults to False, so an ordinary http->https or
            # trailing-slash redirect at the ingress would be reported as a permanent outage and
            # the board would never update again.
            response = http.get(url, follow_redirects=True)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            unreachable = EngineCatalogUnavailable(f"{url} answered HTTP {status}")
            if status < 500:
                raise unreachable from exc
        except httpx.HTTPError as exc:
            unreachable = EngineCatalogUnavailable(f"{url} could not be reached: {exc}")
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            # INVARIANT: BOTH belong here. `.json()` raises UnicodeDecodeError on a body that is
            # not valid UTF-8, and both types are ValueErrors — an uncaught one used to surface
            # from the CLI as a command-line usage error, blaming the operator's arguments for a
            # mangled Engine response.
            raise EngineCatalogUnavailable(_unreadable_body(url, response, exc)) from exc
        if attempt < attempts:
            time.sleep(retry_delay)
    raise (
        unreachable
        if unreachable is not None
        else EngineCatalogUnavailable(f"{url} was never asked")
    )


async def _apply_orphan_visibility(
    store: ScoreStore, configured: Sequence[SeedBenchmark], seeded_ids: set[str]
) -> list[str]:
    """Apply a declared visibility to an existing benchmark this pass did not seed.

    FEATURE: OME-894. A configured row is dropped when the Engine publishes the same id
    (shadowed) or when it claims an Engine-owned id this pass did not read (refused). Both are
    right for TEXT. Neither is right for visibility, which is deployment-owned and must not depend
    on the Engine answering.

    INVARIANT: this never creates a benchmark. During a catalogue outage a configured id the board
    has never seen stays refused — existence and text remain Engine-owned. Only an existing row's
    one deployment-owned column is touched.

    WHY it matters: without this, a transient catalogue failure during the deploy that was meant
    to make the entry challenge private left the board public AND exited zero, so an operator saw
    a green deploy over exposed submissions.
    """
    applied: list[str] = []
    for row in configured:
        if row.visibility is None or row.id in seeded_ids:
            continue
        if await store.set_visibility(row.id, row.visibility):
            applied.append(row.id)
    applied.sort()
    return applied


def _classify_configured(
    configured: Sequence[SeedBenchmark],
    published: set[str],
    engine_owned: set[str],
    existing_ids: set[str],
    report: SeedReport,
) -> list[SeedBenchmark]:
    """Split configured rows into the ones this pass may seed, recording why the rest were not.

    Shadowed: the Engine publishes this id, so its text wins (OME-904). Refused: the row claims an
    Engine benchmark this pass did not read from the Engine, which would let chart values
    impersonate published prose. Everything else is deployment-owned and seeded as given.
    """
    allowed: list[SeedBenchmark] = []
    for row in configured:
        if row.id in published:
            report.shadowed.append(row.id)
        elif (
            row.revision is not None
            or row.case_count is not None
            or row.provenance is not None
            or row.saturation is not None
            or row.revision_notes
            # OME-2159: Engine-owned, exactly like `case_count` — a hand-written Benchmark
            # Overview would let chart values stand in for prose the Engine published.
            or row.overview is not None
            or row.id in engine_owned
        ):
            report.refused.append(row.id)
        elif row.visibility is not None and row.id not in existing_ids:
            # INVARIANT: a row declaring `visibility` OVERRIDES; it never brings a board into
            # being. `_apply_orphan_visibility` already documents this, but it runs later, so
            # during a catalogue outage a NEW Engine-published private board — configured with
            # visibility and no revision, which is the shape `_with_configured_visibility`
            # requires — reached neither `published` nor `engine_owned` and was CREATED here:
            # revisionless, carrying the chart's placeholder text, and accepting submissions,
            # while the deploy exited 0 (review of PR #719).
            report.refused.append(row.id)
        else:
            allowed.append(row)
    report.shadowed.sort()
    report.refused.sort()
    return allowed


def _with_configured_visibility(
    published_rows: Sequence[SeedBenchmark], configured: Sequence[SeedBenchmark]
) -> list[SeedBenchmark]:
    """Lift a deployment-declared `visibility` onto the Engine's published row.

    FEATURE: OME-894 — the entry challenge is Engine-published, and the Engine publishes no
    `visibility` because it is a Scoreboard concern, not an Engine one. A published row is
    otherwise shadowed wholesale, so without this the challenge could never be made private at
    all, and a board flipped by hand would be reset to public by the next deploy.

    INVARIANT: only `visibility` crosses over. The Engine stays the sole authority for every word
    of a benchmark's text (OME-904); this does not reopen chart-authored prose.
    """
    declared = {row.id: row.visibility for row in configured if row.visibility is not None}
    return [
        row.model_copy(update={"visibility": declared[row.id]}) if row.id in declared else row
        for row in published_rows
    ]


async def seed_from_sources(
    *,
    engine_url: str | None,
    configured: Sequence[SeedBenchmark],
    engine_rows: Sequence[SeedBenchmark] | None = None,
    client: httpx.Client | None = None,
    retry_delay: float = _RETRY_DELAY_SECONDS,
) -> SeedReport:
    """Register every benchmark this board should show, with the Engine as the only copy.

    Think of it as a merge with a fixed winner: whatever the Engine publishes is the truth, and
    configuration may only fill gaps the Engine leaves. The subtle part is what happens when
    the Engine says nothing — because "the Engine wins" is vacuous when there is nothing to
    win with, and that is exactly when stale configuration would walk back in.

    Stage 1 — ask whether this board has ever been seeded from a catalogue, BEFORE writing
    anything. Reading this afterwards would let the pass count its own writes and call an empty
    board healthy.
    Stage 2 — obtain the Engine's catalogue. There are two adapters for the same thing: a
    deployment fetches it over HTTP, and a local stack — where the board and the Engine share
    one virtualenv — hands its imported registry straight in as ``engine_rows``. Either way
    those rows are Engine-owned. A fetch failure is recorded, not raised: re-seeding refreshes
    a populated board, so failing a Scoreboard deploy on an unrelated service's health would
    cost availability and buy nothing.
    Stage 3 — decide what configuration is allowed to write. Two entries are refused outright:
    one asserting a ``revision`` the Engine did not publish in this same pass (a revision is
    the Engine's claim about its own benchmark, and configuration restating it is the second
    copy this ticket deletes), and one whose id names an existing Engine-owned row (any row
    carrying a revision). Without this, one transient Engine blip would let the deploy's own
    stale entries overwrite good rows with null descriptions — OME-904 reproduced by its fix.
    Stage 4 — Engine rows win over any surviving configured entry sharing their id.
    Stage 5 — write every row through the same idempotent registration as before.
    Stage 6 — an unreadable catalogue was survivable unless Stage 1 found no seeded row at all.
    Stage 7 — flag public Benchmarks with older revisions and no note on their current revision.
    Read from the board so a note stored on an earlier deploy counts (OME-2001).

    Worked example: the Engine is down, and configuration still lists draco (revision
    ``1c58b30…``, no description) plus hle (no revision). draco is refused twice over — it
    asserts a revision, and it names an Engine-owned row — so the good draco row keeps its
    text; hle is written; the pass exits zero because Stage 1 saw a seeded row.

    Args:
        engine_url: the Engine to read, or None for a deployment that runs without one.
        configured: entries from deployment configuration — the retained legacy demos, plus
            anything the Engine does not publish.
        engine_rows: the Engine's benchmarks supplied directly, for a caller that already has
            the registry in process. Given these, nothing is fetched and ``engine_url`` is
            unused. Passing registry rows as ``configured`` instead would be a bug: they carry
            revisions, so the Stage 3 refusal would reject every one of them.
        client: an HTTP client to use instead of opening one (see
            :func:`fetch_engine_benchmarks`).
        retry_delay: seconds between catalogue attempts (see
            :func:`fetch_engine_benchmarks`).

    Returns:
        A :class:`SeedReport`; ``bootstrap_failed`` is the caller's non-zero exit signal, and
        ``refused``/``rejected`` are what the deploy log must show a human.
    """

    store = ScoreStore()
    # Stage 1 — read the prior state before this pass can contribute to it.
    seeded_before = await store.has_registered_revision()
    existing_rows = await store.list_benchmarks()
    engine_owned = {row.id for row in existing_rows if row.revision is not None}
    existing_ids = {row.id for row in existing_rows}

    report = SeedReport()
    published_rows: list[SeedBenchmark] = list(engine_rows) if engine_rows is not None else []
    if engine_rows is None and engine_url:
        try:
            read = fetch_engine_benchmarks(engine_url, client=client, retry_delay=retry_delay)
        except EngineCatalogUnavailable as exc:
            report.engine_error = str(exc)
        else:
            published_rows = read.rows
            report.rejected = read.rejected

    published_rows = _with_configured_visibility(published_rows, configured)

    allowed = _classify_configured(
        configured, {row.id for row in published_rows}, engine_owned, existing_ids, report
    )

    report.seeded = await seed_benchmarks([*published_rows, *allowed])
    report.revisibled = await _apply_orphan_visibility(
        store, configured, {row.id for row in report.seeded}
    )
    report.bootstrap_failed = report.engine_error is not None and not seeded_before
    # Only public boards offer readers a revision selector.
    report.unnoted = [
        row.id
        for row in report.seeded
        if row.visibility == "public"
        and row.revision is not None
        and await unnoted_current_revision(row.id, row.revision)
    ]
    return report


_BENCHMARKS_ADAPTER = TypeAdapter(list[SeedBenchmark])


def load_benchmarks_json(raw_json: str) -> list[SeedBenchmark]:
    try:
        payload = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid benchmark seed JSON: {exc.msg}") from exc

    try:
        return _BENCHMARKS_ADAPTER.validate_python(payload)
    except ValidationError as exc:
        raise ValueError(f"invalid benchmark seed payload: {exc}") from exc


async def seed_benchmarks(benchmarks: Sequence[SeedBenchmark]) -> list[BenchmarkSchema]:
    store = ScoreStore()
    seeded: list[BenchmarkSchema] = []
    for benchmark in benchmarks:
        # Publish this revision and its notes together, including corrections on older rows.
        async with in_transaction(DEFAULT_CONNECTION):
            row = await store.register_benchmark(
                benchmark_id=benchmark.id,
                display_name=benchmark.display_name,
                description=benchmark.description,
                dataset_url=benchmark.dataset_url,
                revision=benchmark.revision,
                focus=benchmark.focus,
                visibility=benchmark.visibility,
                case_count=benchmark.case_count,
                provenance=benchmark.provenance,
                saturation=benchmark.saturation,
                # OME-2159: explicit None from an Engine row CLEARS a stale stored block.
                overview=benchmark.overview,
            )
            await record_revision_notes(benchmark.id, benchmark.revision_notes)
        seeded.append(row)
    return seeded


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seed scoreboard benchmark definitions.")
    parser.add_argument(
        "--benchmarks-json",
        default=None,
        help=f"JSON benchmark list. Defaults to ${SEED_BENCHMARKS_ENV}; empty list if unset.",
    )
    parser.add_argument(
        "--engine-url",
        default=None,
        help=(
            "Engine origin whose benchmark catalog supplies every published benchmark's text. "
            f"Defaults to ${ENGINE_URL_ENV}; omitted means seed configured entries only."
        ),
    )
    return parser


def _print_report(report: SeedReport) -> None:
    """Say what happened, in the terms an operator reading the deploy log needs."""

    for benchmark in report.seeded:
        print(f"seeded benchmark {benchmark.id}")
    for benchmark_id in report.revisibled:
        # Named rather than silent: this is the line that tells an operator the challenge is
        # actually private, on the deploy where that is the whole point.
        print(f"applied configured visibility to {benchmark_id}")
    for benchmark_id in report.shadowed:
        # Named rather than silent: an operator who added prose to the deploy values needs to
        # know it was ignored, and where the text they see actually comes from.
        print(f"ignored configured entry {benchmark_id}: the Engine publishes it")
    for benchmark_id in report.refused:
        print(
            f"REFUSED configured entry {benchmark_id}: it claims an Engine benchmark this run "
            "did not read from the Engine. Set seedBenchmarks.engineUrl, and keep revisions "
            "and descriptions out of deployment configuration."
        )
    for benchmark_id in report.rejected:
        print(f"REJECTED catalog entry {benchmark_id}: the board could not read it")
    for benchmark_id in report.unnoted:
        print(
            f"WARNING {benchmark_id}: its current revision has no revision note, so a reader "
            "who switches to an older revision cannot tell what changed. Add one in the Engine."
        )
    if report.engine_error is not None:
        # WHY loud: this is the path where the feature is OFF. The deploy still succeeds and
        # the board still serves whatever it held, so nothing else here would tell anyone that
        # benchmark text just stopped being refreshed.
        print(f"WARNING engine catalog unavailable: {report.engine_error}")
        print(
            "WARNING benchmark text was NOT refreshed this deploy; the board is serving "
            "whatever the last successful seed wrote"
        )


async def _run(
    configured: Sequence[SeedBenchmark],
    engine_url: str | None,
    engine_rows: Sequence[SeedBenchmark] | None = None,
) -> int:
    if not configured and not engine_url and not engine_rows:
        print("no benchmarks configured")
        return 0

    settings = Settings()
    await init_db(settings.database_url)
    try:
        report = await seed_from_sources(
            engine_url=engine_url, configured=configured, engine_rows=engine_rows
        )
        _print_report(report)
        if report.bootstrap_failed:
            print("no benchmark carries an Engine revision: this board has never been seeded")
            return 1
    finally:
        await close_db()
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    # WHY: the seed Job is its own process and never runs uvicorn (OME-937).
    configure_logging()
    parser = _build_parser()
    args = parser.parse_args(argv)
    raw_json = args.benchmarks_json or os.getenv(SEED_BENCHMARKS_ENV, "[]")
    engine_url = args.engine_url or os.getenv(ENGINE_URL_ENV) or None
    # WHY parse here rather than inside the run: `parser.error` must only ever describe a bad
    # argument. Wrapping the whole run in `except ValueError` swallowed unrelated ValueErrors
    # from deep inside it — a mangled Engine response surfaced as a command-line usage error.
    try:
        configured = load_benchmarks_json(raw_json)
    except ValueError as exc:
        parser.error(str(exc))
    exit_code = asyncio.run(_run(configured, engine_url))
    if exit_code:
        raise SystemExit(exit_code)


if __name__ == "__main__":
    main()

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from pydantic import (
    AfterValidator,
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictInt,
    ValidationError,
    field_serializer,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError

from .baseline_metadata import BaselineObservation, BaselineProvenance
from .credit_metadata import (
    MAX_AUTHORS,
    AuthorEmail,
    MetadataProblem,
    author_identity,
    authors_metadata_problems,
    paper_metadata_problems,
    validate_storable_json,
)
from .credit_metadata import (
    PAPER_URL_MAX_CHARS as _PAPER_URL_MAX_CHARS,
)
from .credit_metadata import (
    validate_paper_url as _validate_paper_url,
)

# INVARIANT: run_cost_usd mirrors DECIMAL(12, 6) exactly — six decimal places and
# six integer digits, so 0.000001 through 999999.999999.
COST_QUANTUM = Decimal("0.000001")
COST_CEILING = Decimal("999999.999999")
# INVARIANT: the one canonical zero — POSITIVE, at full scale. Decimal("-0") is
# equal to this, so equality can never detect the difference; only is_signed() can.
_ZERO_COST = Decimal("0").quantize(COST_QUANTUM)


def _validate_run_cost(value: Decimal | None) -> Decimal | None:
    """Reject a cost that cannot be stored; normalize every cost that can.

    Only two things are actually unstorable and therefore rejected: a negative or
    non-finite value, and one above the column ceiling. Everything else is
    normalized rather than refused, because a 422 here discards the WHOLE
    submission — the score result along with the cost.

    WHY, in the order the rules apply:
      * float noise on a representable value (0.07 * 3 == 0.21000000000000002) is
        quantized to 0.210000, losing nothing. Rejecting it would discard valid
        scores the moment a client starts summing per-call float costs;
      * zero is canonicalized to POSITIVE zero, since -0.0 otherwise serves the
        string "-0.000000" (spec 2.6);
      * a positive cost below one quantum rounds AWAY from zero, never to zero
        (spec 2.2's second revision, and the D5 invariant it protects).

    AIDEV-NOTE: the bounds cannot move to Field(max_digits=..., decimal_places=...).
    Those constraints run BEFORE this validator, so they would reject the very
    values it exists to normalize.
    """
    # OME-822: absent is legal again, but only beside a status saying the amount is
    # unknowable — `ScoreSubmission.validate_cost_matches_its_status` enforces that
    # pairing. There is nothing to normalize here.
    if value is None:
        return None
    # ge=0 on the field already rejects negatives, and NaN fails that comparison,
    # but +Infinity passes it — and quantize() raises InvalidOperation rather than
    # returning a value, so non-finites have to go before any arithmetic.
    if not value.is_finite():
        raise ValueError("run_cost_usd must be a finite decimal number")
    # INVARIANT: the ceiling is checked BEFORE quantizing. quantize() raises on an
    # absurd exponent (1e30), which would surface as a 500 rather than a 422 —
    # the exact failure this validator exists to close.
    #
    # AIDEV-NOTE: there is deliberately no ceiling re-check after quantizing.
    # quantize is monotone and COST_CEILING sits exactly on the 6dp grid, so
    # anything that would round up past it is already rejected here. An earlier
    # draft had that branch plus a test comment claiming to exercise it; both were
    # wrong — the value never reached it.
    if value > COST_CEILING:
        raise ValueError(f"run_cost_usd must not exceed {COST_CEILING}")
    if value == 0:
        # INVARIANT: zero is always POSITIVE zero. -0.0 passes ge=0 (-0 == 0) and
        # quantize preserves the sign, so it used to serve the string "-0.000000":
        # a negative dollar figure, and backend-dependent besides (Postgres
        # normalizes sign-zero, SQLite keeps it). A client summing signed per-call
        # figures produces -0.0 from 0.0 * -1, so this is received, not theoretical.
        return _ZERO_COST
    # INVARIANT (D5): a positive cost is NEVER stored as zero — that would publish a
    # run which cost real money as free and hand it the cheapest slot on the Pareto
    # frontier. Clamping to one quantum expresses exactly that: it rounds away from
    # zero, so the figure is never understated (it cannot buy frontier position) and
    # the submission is never discarded, which rejecting did — the score result
    # went with it. Overstates by at most one quantum. See spec 2.2's 2nd revision.
    return max(value.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP), COST_QUANTUM)


def _serialize_run_cost(value: Decimal | None) -> str | None:
    """Pin the JSON form to exactly 6 decimal places.

    WHY: Pydantic emits Decimal as a JSON *string* carrying whatever scale and
    notation the value happens to have — "12.5" from SQLite, "12.500000" from a
    padded Postgres DECIMAL, "1E+3" for a cost submitted as 1e3. That is a
    backend-dependent wire format, and it breaks the feature this field exists
    for: OME-770's frontier and cheapest-run stat are computed in JavaScript,
    where `<` on strings is lexicographic ("10" < "9.5" is true), so an unpinned
    scale makes $1000 rank cheaper than $3.50 and renders 1E+3 in the Cost column.
    Quantizing on read also normalizes the scale of rows written before the
    validator existed, and normalizes sign-zero — without which a stored
    "-0.000000" (reachable by raw SQL) would still serve a negative figure.

    It does NOT repair a row outside DECIMAL(12, 6): quantize RAISES on those
    rather than normalizing, which is why the row loop guards the conversion
    (spec 2.7).

    AIDEV-NOTE: a fixed-scale string does not make that hazard impossible —
    "1000.000000" < "3.500000" is still true. It forces consumers to convert
    explicitly (parseFloat), which is reviewable in a way a bare `<` on two
    numbers is not. Pass 2 must convert before comparing, and its frontier tests
    must cover values of differing integer width. See spec 2.4.
    """
    if value is None:
        return None
    if value == 0:
        return f"{_ZERO_COST:f}"
    # INVARIANT (D5) on the READ side too: a positive cost must never be published as
    # zero. The validator clamps on the way in, but a row written by raw SQL — or
    # before the validator existed — can hold a sub-quantum positive, and quantizing
    # alone would render it "0.000000", i.e. a run that cost money shown as free.
    # Found in review: stored Decimal("4E-7") serialized to "0.000000".
    quantized = max(value.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP), COST_QUANTUM)
    return f"{quantized:f}"


# INVARIANT: the ONE definition of the cost's wire form, shared by every read DTO.
# The RankedLeaderboardEntry / HistorySubmission / ScoreSchema duplication has
# already caused two defects (a 500 and a silent omission), so the serializer is
# attached to a type rather than repeated per class. `when_used="json"` is
# deliberate: _ranked_entry splats entry.model_dump() in PYTHON mode and must keep
# receiving a Decimal, not a string.
RunCostUsd = Annotated[
    Decimal | None,
    PlainSerializer(_serialize_run_cost, return_type=str | None, when_used="json"),
]

# FEATURE: OME-822 / OME-1251 D4 — whether a submitted cost can be believed as a number.
#
# INVARIANT: a RUN-level vocabulary, NOT the gateway's per-call `DirectCostStatus`. A run is many
# calls; no member of that vocabulary can say "forty priced, three not", which is the common case.
#
#   complete     every component priced — the amount is exact and is stored
#   partial      the amount is not derivable, but cache saved-cost evidence exists, so a real
#                lower bound is known even though the total is not
#   unavailable  not derivable and no cost evidence at all
#
# `partial` and `unavailable` behave identically today — both store a null amount and so leave
# every cost-bearing surface. The distinction is kept because this is a STORED column: if the
# board ever shows a lower bound somewhere, `partial` is the set it applies to, and widening the
# vocabulary later would cost a migration plus another one-directional client rollout.
RunCostStatus = Literal["complete", "partial", "unavailable"]

# INVARIANT: a baseline's metadata is operator-supplied (via the import CLI, not a
# public HTTP endpoint) but still bounded, so one bad import can't make
# GET /v1/leaderboard/{id} fail to serialize for every consumer (found in PR review).
_METADATA_MAX_DEPTH = 4
_METADATA_MAX_BYTES = 4096


def _metadata_depth(value: object, current: int = 0) -> int:
    # WHY: stop at the rejection boundary, never recurse through hostile input.
    if current <= _METADATA_MAX_DEPTH:
        if isinstance(value, dict):
            return max((_metadata_depth(v, current + 1) for v in value.values()), default=current)
        if isinstance(value, list):
            return max((_metadata_depth(v, current + 1) for v in value), default=current)
    return current


def _validate_bounded_metadata(value: dict[str, Any] | None) -> dict[str, Any] | None:
    # WHY: shared by both the import DTO and the read schema — a bad row must never
    # reach storage in the first place, but bounding the read side too means the
    # invariant holds regardless of how a row got into the database (found in PR
    # review: metadata was previously bounded on import only).
    if value is None:
        return value
    if _metadata_depth(value) > _METADATA_MAX_DEPTH:
        raise PydanticCustomError(
            "metadata_too_deep",
            "metadata must not be nested past {max_depth} levels deep",
            {"max_depth": _METADATA_MAX_DEPTH},
        )
    if len(json.dumps(value)) > _METADATA_MAX_BYTES:
        raise ValueError(f"metadata must serialize to at most {_METADATA_MAX_BYTES} bytes")
    # INVARIANT: imported evidence must round-trip through SQLite, PostgreSQL JSONB
    # and the public UTF-8 response. Check keys and nested values before persistence.
    validate_storable_json(value)
    return value


def _expanded_metadata_size(value: dict[str, Any]) -> int:
    # WHY: keep the existing ASCII-JSON budget and also account for JSONB's fixed
    # decimal notation. This runs only after the shared depth/size check passes.
    try:
        size = len(json.dumps(value, allow_nan=False))
    except ValueError as exc:
        raise PydanticCustomError("metadata_non_finite", "metadata numbers must be finite") from exc
    pending: list[Any] = [value]
    while pending and size <= _METADATA_MAX_BYTES:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, float):
            size += max(0, len(format(Decimal(str(item)), "f")) - len(json.dumps(item)))
    return size


def _publish_submitter(value: str | None) -> str | None:
    """Publish the local part of an email, never the domain.

    WHY: since OME-404 this field holds the mesh-verified address from the Cloudflare
    Access identity header, and the read API is PUBLIC and unauthenticated — a
    harvester can pull every submitter's address straight out of
    `GET /v1/leaderboard/{id}`. Stripping in the portal would have looked correct
    while leaving the JSON exposed, so the trim lives here, where every consumer
    (portal, SDK notebook view, anything future) is served from one place.

    INVARIANT: this is a SERIALIZER, not a validator. The stored value keeps its
    domain so OpenMined can still contact a submitter and audit which verified
    identity produced a score. Do NOT move this onto ScoreSubmission — that carries
    the value inbound, and trimming there would write the truncated form to the
    database irreversibly.

    AIDEV-NOTE: this is a stopgap, not privacy. `filip.boltuzic` still names a
    person, `first.last@domain` is trivially reconstructed, and
    trask@openmined.org and trask@gmail.com both render `trask` — two testers on
    different domains become indistinguishable on a board that attributes credit.
    A real username field is the fix; OME-772 records that none exists (OME-834).
    """
    if value is None:
        return value
    # WHY whitespace is REMOVED rather than treated as a signal: three review passes
    # tried to read intent from whitespace, and each fixed one half while breaking
    # the other.
    #   pass 1 gated on `@` alone     -> " @openmined.org" published " ", a BLANK
    #                                    submitter, and the SDK's _text rejects
    #                                    blank-after-strip, raising LeaderboardError
    #                                    for the WHOLE board off one poisoned row;
    #   pass 2 rejected ALL whitespace -> "trask@openmined.org " (one trailing space)
    #                                    published the full domain — the exposure this
    #                                    function exists to close, beaten by a space;
    #   pass 3 stripped only the ends  -> "me @ openmined.org" still published whole,
    #                                    and a harvester just normalises it back.
    #
    # The owner settled the question underneath all three (2026-08-15): this field is
    # an IDENTITY, not a display name. So the test is simply "is this an address?" —
    # whitespace is formatting noise wherever it sits, not evidence of intent.
    #
    # INVARIANT: the blank-local hazard stays closed. With every space gone, an empty
    # local part is empty rather than blank, so "  @openmined.org  " falls through to
    # the untouched original instead of publishing "  ".
    #
    # AIDEV-NOTE: this is still a read-time GUESS about a value nothing constrains on
    # the way in — the reason it took four passes. OME-840 closes it properly by
    # validating the address on the write path; when that lands this can stop guessing.
    candidate = "".join(value.split())
    if "@" not in candidate:
        return value
    local, _, domain = candidate.rpartition("@")
    # A public address needs a non-empty local part and a DOTTED domain. That dot is
    # what keeps free text safe: "Team A @ OpenMined" collapses to "TeamA@OpenMined",
    # whose domain is a word rather than a host, so it passes through whole. Same for
    # the handle form, `user@github`.
    return local if local and "." in domain else value


# INVARIANT: the ONE definition of how a submitter reaches a client, shared by every
# read DTO so the four cannot drift. `when_used="json"` is deliberate — _ranked_entry
# splats entry.model_dump() in PYTHON mode and must keep receiving the stored value.
SubmittedBy = Annotated[
    str | None,
    PlainSerializer(_publish_submitter, return_type=str | None, when_used="json"),
]

# INVARIANT: counting distinct people must not turn repeated author entries into
# an unbounded public write. This matches the established metadata envelope.
_AUTHORS_MAX_BYTES = 4096
# Shared with the `authors_metadata` key cap (`credit_metadata.MAX_AUTHORS`).
_AUTHORS_MAX_DISTINCT = MAX_AUTHORS

# FEATURE: OME-1181 — the declared candidate model routes.
#
# WHY a count cap AND a byte cap: 32 routes of 255 characters is still 8 KiB of
# client-controlled text arriving on a public write path. Same reasoning and the
# same envelope as `authors` above and `metadata`.
#
# WHY 32: the live maximum on any board is 4 (a three-member fusion plus its
# synthesizer). A recipe naming 32 distinct models is already implausible, so the
# cap bounds the payload without constraining any real submission.
_MODELS_MAX_ROUTES = 32
_MODELS_MAX_BYTES = 4096

# INVARIANT: this mirrors the Client's own route grammar (`_MODEL_ROUTE_RE` in
# `packages/screamingface/.../_evaluation/candidate.py:429`), anchored. The two ends must agree
# on what a route is, or the Client compiles an expression the board then rejects at submit —
# a failure that would only appear in the field, after a release.
_MODEL_ROUTE_PATTERN = r"^[A-Za-z0-9\-_.~]+(?:/[A-Za-z0-9\-_.~]+)*$"

ModelRoute = Annotated[str, Field(max_length=255, pattern=_MODEL_ROUTE_PATTERN)]


def _author_identity(author: str) -> str:
    """The one comparison identity for author validation and publication."""
    return author_identity(author)


def _publish_authors(value: list[str] | None) -> list[str] | None:
    """Publish one unambiguous credit per distinct author.

    INVARIANT: duplicate detection and the submission cap use the same full-address,
    case-insensitive identity. The first submitted spelling and order win, while storage
    remains untouched because this function runs only as a JSON serializer.

    WHY domains appear only for collisions: OME-834's privacy rule remains the default,
    but two distinct people with the same local part cannot both publish as the same name.
    The domain is the minimum already-stored discriminator that makes that row truthful.
    """
    if value is None:
        return None
    return [published for _, published in _published_names(value)]


def _published_names(value: list[str]) -> list[tuple[str, str]]:
    """Each distinct author with the name it is published under, in `_publish_authors`' order.

    AIDEV-NOTE (OME-1596): split out of `_publish_authors` unchanged so `authors_metadata` keys are
    published under exactly the name the same author has in the published `authors` list.
    """
    distinct: list[tuple[str, str]] = []
    seen: set[str] = set()
    for author in value:
        identity = _author_identity(author)
        if identity not in seen:
            seen.add(identity)
            published = _publish_submitter(author)
            # `author` is non-null, so this is type narrowing rather than a raw-address fallback.
            distinct.append((author, published if published is not None else author))

    local_counts: dict[str, int] = {}
    for _, published in distinct:
        local = published.casefold()
        local_counts[local] = local_counts.get(local, 0) + 1

    return [
        (author, author if local_counts[published.casefold()] > 1 else published)
        for author, published in distinct
    ]


def _publish_authors_metadata(
    value: dict[str, dict[str, Any]], credit_line: list[str]
) -> dict[str, dict[str, Any]]:
    """`authors_metadata` keyed as each author appears in the published `authors` list.

    FEATURE: OME-1596 (spec section 4, option A) — `ana@uni.edu` publishes as `ana`, and as the full
    address only when two credited authors share a local part, exactly as `authors` does.

    INVARIANT: a SERIALIZER, never a change to stored data, so a later "not public" or "known keys
    only" decision is a change here with no migration. A key matching no credited author (the
    store refuses and prunes those, so only a raw write can leave one) falls back to the local-part
    rule, never to the full address.
    """
    names = {author_identity(author): name for author, name in _published_names(credit_line)}
    published: dict[str, dict[str, Any]] = {}
    for key, entry in value.items():
        fallback = _publish_submitter(key)
        published[names.get(author_identity(key), fallback if fallback is not None else key)] = (
            entry
        )
    return published


def _raise_metadata_problems(title: str, problems: list[MetadataProblem]) -> None:
    """Raise every problem at once, each at its own location (`body.<field>.<key>` in a 422).

    WHY a `ValidationError` raised from a model validator: pydantic merges its line errors into the
    request's, so a client gets one entry per problem rather than one string listing them all.
    The message travels in the context, so a key holding `{` cannot break the template.
    """
    if not problems:
        return
    raise ValidationError.from_exception_data(
        title,
        [
            InitErrorDetails(
                type=PydanticCustomError("metadata_invalid", "{message}", {"message": p.message}),
                loc=p.loc,
                input=p.keys or p.loc[-1],
            )
            for p in problems
        ],
    )


def _metadata_problems(
    authors_metadata: dict[str, Any] | None, paper_metadata: dict[str, Any] | None
) -> list[MetadataProblem]:
    problems: list[MetadataProblem] = []
    if authors_metadata is not None:
        problems += authors_metadata_problems(authors_metadata)
    if paper_metadata is not None:
        problems += paper_metadata_problems(paper_metadata)
    return problems


def _url_disagreement(paper_metadata: dict[str, Any] | None, paper_url: str | None) -> bool:
    """Whether a request's two spellings of the paper link disagree (owner, 2026-10-15: a 422).

    `paper_metadata` is replaced whole, so an object without `url`, or `null`, says "no link".
    """
    stated = None if paper_metadata is None else paper_metadata.get("url")
    return stated != paper_url


# The OpenAPI wording for the two metadata objects, shared by the request and read schemas.
_AUTHORS_METADATA_RULES = (
    "Open metadata about the credited authors, keyed by an author email that appears in `authors` "
    "(or the submitter's, when `authors` is absent); two keys for one author after case folding "
    "are refused. Each entry is an object of at most 20 keys of 1 to 64 characters. Known keys: "
    "`full_name` and `institution` (text, at most 200 characters). Any other key holds text of "
    "at most 500 characters, a finite number or a boolean. Text must not contain the NUL "
    "character or a lone surrogate. At most 10 author keys, each at most 255 characters. "
    "The whole object must fit in 64 KiB of compact ASCII-escaped JSON, including any "
    "integer expansion on a PostgreSQL round trip."
)
_PAPER_METADATA_RULES = (
    "Open metadata about the paper behind the score: at most 20 keys of 1 to 64 characters. "
    "Known keys: `title` (at most 300 characters), `citation` (at most 2,000), and `url`, which "
    "follows the `paper_url` rules and is the same value as `paper_url` (it is stored there; the "
    "two must agree when both are sent). Any other key holds text of at most 500 characters, a "
    "finite number or a boolean. Text must not contain the NUL character or a lone surrogate."
    " The whole object, including `url`, must fit in 64 KiB of compact ASCII-escaped JSON, "
    "including any integer expansion on a PostgreSQL round trip."
)
_REPLACE_RULE = (
    " A sent object replaces the stored one whole. On same-owner resubmission, an absent field "
    "or explicit `null` leaves it unchanged; use PATCH with `null` to clear it."
)

_URL_DISAGREEMENT = MetadataProblem(
    ("paper_metadata", "url"), "paper_metadata.url and paper_url must be equal when both are sent"
)


# INVARIANT: author addresses are full in Python mode (staff export) and local-part-only in
# public JSON. Keeping the serializer on one shared type prevents the three read DTOs from
# drifting and exposing domains on only one endpoint.
Authors = Annotated[
    list[str] | None,
    PlainSerializer(_publish_authors, return_type=list[str] | None, when_used="json"),
]


def _validate_bounded_authors(value: list[str] | None) -> list[str] | None:
    """The author-list bounds, shared by `ScoreSubmission` and `ScoreMetadataPatch`.

    INVARIANT: the cap protects credit cardinality, not raw audit history. The serializer uses this
    exact key when it collapses repeated identities. A PATCH must apply the SAME bounds as a POST,
    so both call this one function.
    """
    if value is None:
        return value
    validate_storable_json(value)
    if len({_author_identity(author) for author in value}) > _AUTHORS_MAX_DISTINCT:
        raise ValueError(f"authors must credit at most {_AUTHORS_MAX_DISTINCT} distinct people")
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    if len(encoded) > _AUTHORS_MAX_BYTES:
        raise ValueError(f"authors must serialize to at most {_AUTHORS_MAX_BYTES} bytes")
    return value


PaperUrl = Annotated[
    str,
    Field(min_length=1, max_length=_PAPER_URL_MAX_CHARS),
    AfterValidator(_validate_paper_url),
]


# FEATURE: OME-1307 — the frozen copy id in the AI Gateway: a UUID, stored in lower case.
# INVARIANT: the same spelling on the submission, on a recorded reproduction and in the column
# width (`VARCHAR(36)`). `UUID(...)` is the check and `str(...)` the stored form, so the same copy
# sent in upper case or without hyphens is the same value, and a trailing newline is refused.
def _validate_frozen_copy_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise ValueError("frozen_copy_id must be a UUID") from exc


FrozenCopyId = Annotated[str, AfterValidator(_validate_frozen_copy_id)]
# `complete`: the frozen copy holds every call, so a replay can answer it. `partial`: not.
CaptureStatus = Literal["complete", "partial"]
# A 32-bit signed INT, the width of the column. Anything wider would fail on PostgreSQL after
# passing here, so it is refused as a 422 instead of reaching the database.
AnswerSeed = Annotated[int, Field(ge=-(2**31), le=2**31 - 1)]
# FEATURE: OME-1307 / Q29 — the SDK's case digest: sha256 hex, lower case, 64 characters. The board
# compares it as sent and never recomputes it, so the pattern is the whole check.
CaseDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


# The exact primary score the Engine Benchmark produced: any finite number, higher is better. One
# annotation for the submitted score and the replayed one, so the two are compared as the same type.
ExactScore = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class ClientInfo(BaseModel):
    """Optional client metadata for a score submission."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    version: str | None = None
    platform: str | None = None


class FieldErrorDetail(BaseModel):
    """Field-specific HTTP error detail."""

    model_config = ConfigDict(extra="forbid")

    field: str
    message: str


class FieldErrorResponse(BaseModel):
    """HTTP error response for errors tied to a request field."""

    model_config = ConfigDict(extra="forbid")

    detail: FieldErrorDetail


class MessageErrorResponse(BaseModel):
    """HTTP error response with a flat detail message."""

    model_config = ConfigDict(extra="forbid")

    detail: str


class CodedErrorDetail(BaseModel):
    """A machine-readable refusal: a stable `code` plus a human `message`."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class CodedErrorResponse(BaseModel):
    """HTTP error response whose detail carries a stable code (for example `not_score_owner`)."""

    model_config = ConfigDict(extra="forbid")

    detail: CodedErrorDetail


class ExistingRegradeDetail(CodedErrorDetail):
    """The 409 `already_regraded` refusal, naming the re-grade that already exists (OME-1909).

    WHY the id: a client whose first POST succeeded but whose answer was lost retries and gets this
    409; the id is how it finds the row it made.
    """

    existing_score_id: UUID


class ExistingRegradeResponse(BaseModel):
    """HTTP error response for a second re-grade of one source (OME-1909)."""

    model_config = ConfigDict(extra="forbid")

    detail: ExistingRegradeDetail


class ScoreSubmission(BaseModel):
    """Input DTO for score ingestion."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    benchmark_id: str
    # WHY optional: the deployed Client sends this nested in `metadata` rather than as a typed
    # field, so the store resolves either shape (_resolve_benchmark_revision). Requiring it
    # here would 422 every submission in the field; see OME-775 D5.
    benchmark_revision: str | None = None
    spec_id: str
    url4_expression: Annotated[str, Field(max_length=32_000)]
    submitted_by: str | None = None
    # None means the client did not specify a credit line; reads then derive [submitted_by].
    # An explicit list is exact — the submitter is not auto-added (OME-1051 D1).
    authors: Annotated[list[AuthorEmail], Field(min_length=1)] | None = None
    # FEATURE: OME-1307 — a link to the paper behind this result. None means "not given", so a
    # same-owner resubmit without it keeps the stored link (an older SDK never sends it).
    # AIDEV-NOTE: deliberately absent from `_content_hash`, like `authors`: it is display-only.
    paper_url: PaperUrl | None = None
    # FEATURE: OME-1596 — open author and paper metadata (`scores/credit_metadata.py`). None means
    # "not given": omission and explicit null on a same-owner resubmit keep the stored objects
    # (owner decision, 2026-10-19); clearing requires PATCH. A sent object
    # replaces the stored one WHOLE; `paper_metadata.url` is the same value as `paper_url`.
    # AIDEV-NOTE: the shape is checked here; whether every `authors_metadata` key is a credited
    # author is checked by the store under the row lock, against the authors the row will hold.
    authors_metadata: dict[str, Any] | None = Field(
        default=None, description=_AUTHORS_METADATA_RULES + _REPLACE_RULE
    )
    paper_metadata: dict[str, Any] | None = Field(
        default=None,
        description=_PAPER_METADATA_RULES
        + _REPLACE_RULE
        + " An object without `url` clears the link; one holding only `url` stores `{}`.",
    )
    # FEATURE: OME-1181 — the candidate's DECLARED model routes, as composed in the recipe.
    #
    # WHY optional: this field deploys BEFORE the Client that populates it (OME-1179
    # constraint 1). `extra="forbid"` above means the rollout is one-directional — a Client
    # sending an unknown field to an older board gets a 422 — so the board must tolerate its
    # absence or the deploy order reverses and every in-field submission breaks.
    #
    # INVARIANT: `None` and `[]` are different. None is "the client did not send them"; an
    # empty list would claim the run used no models at all, which no real submission can mean
    # (`CandidateResult.models` is required and non-empty at the Client) and which would store
    # an unclassifiable row that looks populated.
    #
    # AIDEV-NOTE: deliberately absent from `_content_hash`. These routes are a richer
    # projection of what `url4_expression` already carries, and that IS hashed — see the
    # invariant on `_content_hash` in store.py before changing this.
    models: Annotated[list[ModelRoute], Field(min_length=1)] | None = None
    score: ExactScore
    total_questions: int
    correct_questions: int | None = None
    # FEATURE: how many of the run's `total_questions` Cases got a grade. A Case goes ungraded
    # when the Candidate call errors or times out, or the judge gives no readable verdict, so
    # `total_questions - graded_questions` is the number of Cases the run failed on.
    #
    # WHY optional: `extra="forbid"` above makes the rollout one-directional, so the scoreboard
    # must accept every client that predates the field. INVARIANT: None is "not reported", never
    # "none failed"; nothing may default it to `total_questions` or to 0.
    #
    # INVARIANT: a STRICT integer, unlike its lax neighbours. Coercion would publish a count
    # nobody sent: JSON `true` stored as 1, the string "505" stored as 505.
    #
    # AIDEV-NOTE: deliberately absent from `_content_hash` and from `_replay_updates`, like
    # `correct_questions`: it describes one execution, it is not what the recipe is.
    graded_questions: StrictInt | None = None
    ran_with_providers: list[str]
    ran_at_local: datetime | None = None
    # Nested client metadata, matching the SF "Publish to Leaderboard" wire shape
    # (D-SCORE-006). Persisted onto the flat client_* columns by the store.
    client: ClientInfo | None = None
    metadata: dict[str, Any] | None = None
    # GOAL (OME-822): every direct submission reports a cost. A fully cache-served
    # run genuinely costing nothing is represented by 0; a client that can determine
    # its cost and stays silent is a client bug.
    #
    # NOT ENFORCED YET — this is the EXPAND phase. The field below is optional and
    # nullable, and a submission omitting BOTH it and `run_cost_status` is accepted.
    # `OME-1258` is what turns the goal into a 422, once `OME-1252` is live in the SDK
    # version submitters actually run. See the note on `run_cost_status` below.
    #
    # Database and read DTOs deliberately remain nullable because imported and
    # legacy rows can still have no known cost. Decimal, not float — this is money.
    # INVARIANT: the request contract mirrors the column exactly — DECIMAL(12, 6).
    # `ge=0` alone let three failures through, each reproduced live:
    #   0.0000009 -> accepted (201) and silently stored as 0.000001, publishing a
    #     figure the submitter never sent;
    #   1000000   -> accepted on SQLite, but seven integer digits overflow
    #     DECIMAL(12, 6) on Postgres, so it passed locally and would fail in
    #     production;
    #   1e30      -> reached the database and returned HTTP 500 instead of 422.
    #
    # AIDEV-NOTE: the bounds are enforced by the validator below, NOT by
    # Field(max_digits=..., decimal_places=...). Those constraints run BEFORE an
    # after-validator, so they would reject the float-noise values that spec 2.2
    # requires us to quantize and accept. `ge=0` stays here (it also rejects NaN,
    # which fails the comparison); allow_inf_nan=False stops +Infinity, which
    # would pass ge=0 and then raise inside quantize().
    #
    # OME-822/OME-1251 D1: OPTIONAL. An absent amount is legal beside a status that says it is
    # unknowable, and the model validator below enforces that pairing in both directions.
    #
    # AIDEV-NOTE: omitting BOTH this and `run_cost_status` is ACCEPTED, and stores an unlabelled
    # row indistinguishable from a legacy one. Read `validate_cost_matches_its_status` below — it
    # returns early on a null status. An earlier revision of this comment claimed the pair was
    # rejected; that was never true on this head, and
    # `test_a_submission_with_neither_amount_nor_status_stays_unlabelled` pins the real
    # behaviour. `OME-1258` is what starts refusing it.
    run_cost_usd: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    # INVARIANT (OME-1251 D4): a RUN-level vocabulary, deliberately not the gateway's per-call
    # `DirectCostStatus`. A run has many calls, and no member of that vocabulary can express
    # "forty priced, three not" — the common case and the one that matters.
    #
    # OPTIONAL, and that is the EXPAND half of a deliberate expand/contract split (OME-1258).
    #
    # WHY not required, which is what OME-822 asks for: the deployed SDK sends `run_cost_usd`
    # and no status (`packages/screamingface/.../leaderboards.py:445` on main). A required field
    # here 422s EVERY live submission the moment this deploys — including payloads carrying a
    # perfectly good cost — and the client cannot ship first either, because an older board is
    # `extra="forbid"` and rejects the unknown field. That is a deadlock, and this PR's own
    # documented deploy order could not work (review of PR #841, 2026-09-22).
    #
    # `OME-1258` flips it to required once `OME-1252` is released and confirmed live in the SDK
    # version submitters actually run. Until then silence is accepted, which is precisely the
    # thing OME-822 exists to stop — so the flip is a ticket, not a maybe.
    run_cost_status: RunCostStatus | None = None
    # FEATURE: OME-1325 / OME-1251 D5 — what this run's cache hits would have cost.
    #
    # WHY a second field and not a correction to `run_cost_usd`: the amount above is what the run
    # SPENT, and a cache hit costs nothing upstream. The cost to REPRODUCE is
    # `run_cost_usd + cache_saved_cost_usd`, derived at the point of use. D5 keeps the parts
    # separate so the board can store real data now and choose the basis later; a pre-summed
    # number would be silently low until `OME-1287` lands, with no way to tell how low.
    #
    # INVARIANT: PROVIDER-AUTHORED money only. The archive-matched saving travels in its own field
    # below (`OME-1251` D7), so the board keeps the provenance and can label it later.
    #
    # INVARIANT: ONE-WAY pairing only. `partial` beside a null here stays ACCEPTED: a `partial`
    # run has a saved-cost sum by definition, but `OME-1252` ships the status and NOT this field,
    # and `OME-1326` adds it later, so between those releases every `partial` submission
    # legitimately lacks it. Refusing that would be the deadlock review found in PR #841 (P1-1).
    #
    # The other direction is refused (`validate_saved_cost_matches_its_status` below):
    # `unavailable` means NO cost evidence, so any saving beside it is a contradiction. Older
    # clients never send this field, so nothing deployed can trip it (review of PR #1055, P2).
    cache_saved_cost_usd: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    # FEATURE: OME-1382 / OME-1251 D7 (owner, 2026-10-02, reverses D3) — what this run's cache hits
    # would have cost, priced from the archive (another call of the same model and kind). Summed
    # with the spend and the reported saving at the point of use; never sent pre-summed.
    cache_saved_cost_archive_usd: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    # FEATURE: OME-1307 — which frozen copy holds this run and whether it holds every call of it.
    #
    # WHY optional: like `paper_url`, these deploy BEFORE the SDK that sends them (`extra="forbid"`
    # makes the rollout one-directional), and the SDK omits each one when it is NULL.
    #
    # INVARIANT: `frozen_copy_id` needs `capture_status` (below). `capture_status` alone is legal: a
    # run that failed to open its copy has a status and no copy id.
    #
    # AIDEV-NOTE: deliberately absent from `_content_hash`. They describe one execution of a recipe,
    # as the cost fields do, and a resubmit only FILLS them (`_replay_updates`).
    frozen_copy_id: FrozenCopyId | None = None
    capture_status: CaptureStatus | None = None
    answer_seed: AnswerSeed | None = None
    # FEATURE: OME-1307 / Q29 — the case digest. Needs `capture_status`, like the copy id.
    case_digest: CaseDigest | None = None

    @field_validator("metadata")
    @classmethod
    def validate_bounded_metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        _validate_bounded_metadata(value)
        # INVARIANT: PostgreSQL expands exponent numbers when storing JSONB.
        if value is not None and _expanded_metadata_size(value) > _METADATA_MAX_BYTES:
            raise ValueError(f"metadata must expand to at most {_METADATA_MAX_BYTES} bytes")
        return value

    @model_validator(mode="after")
    def validate_frozen_copy_id_has_a_capture_status(self) -> ScoreSubmission:
        """INVARIANT (I1): a copy id or a case digest without a status is incoherent, so refused."""
        if self.frozen_copy_id is not None and self.capture_status is None:
            raise ValueError("frozen_copy_id requires capture_status")
        if self.case_digest is not None and self.capture_status is None:
            raise ValueError("case_digest requires capture_status")
        return self

    @model_validator(mode="after")
    def validate_credit_metadata(self) -> ScoreSubmission:
        problems = _metadata_problems(self.authors_metadata, self.paper_metadata)
        if (
            self.paper_url is not None
            and self.paper_metadata is not None
            and _url_disagreement(self.paper_metadata, self.paper_url)
        ):
            problems.append(_URL_DISAGREEMENT)
        _raise_metadata_problems("ScoreSubmission", problems)
        return self

    @field_validator("cache_saved_cost_usd", "cache_saved_cost_archive_usd")
    @classmethod
    def validate_cache_saved_cost(cls, value: Decimal | None) -> Decimal | None:
        # Money's domain is already defined once, by the amount this figure sits beside. A second
        # money field with its own rules is how the two drift apart.
        return _validate_run_cost(value)

    @model_validator(mode="after")
    def validate_saved_cost_matches_its_status(self) -> ScoreSubmission:
        """INVARIANT: a saving is cost evidence, so it cannot sit beside `unavailable`.

        Any non-null value, including 0 — not just a positive one. The SDK derives `partial`
        whenever the reported sum is present, so a correct client can never send `unavailable`
        with a saving of any value. The reverse (`partial` without a saving) is deliberately
        allowed for the staged rollout; see the field comment.
        """
        for name in ("cache_saved_cost_usd", "cache_saved_cost_archive_usd"):
            if self.run_cost_status == "unavailable" and getattr(self, name) is not None:
                raise ValueError(
                    f"{name} must be absent when run_cost_status is 'unavailable': "
                    "a saving is cost evidence"
                )
        return self

    @model_validator(mode="after")
    def validate_cost_matches_its_status(self) -> ScoreSubmission:
        """INVARIANT: when a status IS given, `complete` if and only if an amount is present.

        A contract admitting two spellings of the same fact gets both, and the board then has to
        guess which one the client meant. `complete` asserts an exact amount, so asserting it
        without one is incoherent; an amount beside a status saying it is unknowable is the same
        incoherence from the other side. Refusing both keeps `run_cost_status` a fact about the
        amount rather than a second opinion on it.

        INVARIANT: an ABSENT status beside an amount resolves to `complete`. That is not a guess
        — an amount IS the claim the status would make. Resolving here rather than at the store
        means the submission object, the stored row and the response all carry the same fact,
        and it keeps pre-OME-1252 clients producing correctly labelled rows instead of a
        population the flip in `OME-1258` would have to clean up afterwards.

        INVARIANT (OME-1325): an ABSENT status beside only a SAVING resolves to `partial`. A saving
        is cost evidence, so the row is not legacy-shaped, and `partial` is exactly what the SDK
        derives for an unpriced run with a reported saving. Leaving it null would write a row that
        claims to predate cost reporting while carrying a field only new clients send — and replay
        could never repair it, since the snapshot fill needs all three stored fields null (review of
        PR #1055, round 2).

        An absent status with NEITHER amount stays absent: that is a legacy-shaped row, and the
        board genuinely does not know whether the client looked. `OME-1258` is what starts
        refusing it.
        """
        if self.run_cost_status is None:
            if self.run_cost_usd is not None:
                self.run_cost_status = "complete"
            elif (
                self.cache_saved_cost_usd is not None
                or self.cache_saved_cost_archive_usd is not None
            ):
                self.run_cost_status = "partial"
            return self
        priced = self.run_cost_status == "complete"
        if priced and self.run_cost_usd is None:
            raise ValueError("run_cost_usd is required when run_cost_status is 'complete'")
        if not priced and self.run_cost_usd is not None:
            raise ValueError(
                f"run_cost_usd must be absent when run_cost_status is {self.run_cost_status!r}"
            )
        return self

    @field_validator("metadata")
    @classmethod
    def _storable_metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        validate_storable_json(value)
        return value

    @field_validator("authors")
    @classmethod
    def validate_distinct_authors(cls, value: list[str] | None) -> list[str] | None:
        return _validate_bounded_authors(value)

    @field_validator("models")
    @classmethod
    def validate_bounded_models(cls, value: list[str] | None) -> list[str] | None:
        # INVARIANT: both caps are needed. The route count alone still admits 32 maximum-length
        # routes, and the byte cap alone still admits thousands of short ones.
        if value is None:
            return value
        if len(value) > _MODELS_MAX_ROUTES:
            raise ValueError(f"models must name at most {_MODELS_MAX_ROUTES} routes")
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        if len(encoded) > _MODELS_MAX_BYTES:
            raise ValueError(f"models must serialize to at most {_MODELS_MAX_BYTES} bytes")
        return value

    @field_validator("run_cost_usd")
    @classmethod
    def validate_run_cost(cls, value: Decimal | None) -> Decimal | None:
        return _validate_run_cost(value)

    @field_validator("url4_expression")
    @classmethod
    def validate_url4_expression(cls, value: str) -> str:
        if not value:
            raise ValueError("url4_expression must be non-empty")
        return value

    @field_validator("benchmark_id", "spec_id")
    @classmethod
    def validate_identifiers(cls, value: str) -> str:
        if not value:
            raise ValueError("identifier fields must be non-empty")
        return value

    @field_validator("total_questions")
    @classmethod
    def validate_total_questions(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("total_questions must be positive")
        return value

    @field_validator("correct_questions")
    @classmethod
    def validate_correct_questions(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("correct_questions must be non-negative")
        return value

    @field_validator("graded_questions")
    @classmethod
    def validate_graded_questions(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("graded_questions must be non-negative")
        return value

    @model_validator(mode="after")
    def validate_questions(self) -> ScoreSubmission:
        if self.correct_questions is not None and self.correct_questions > self.total_questions:
            raise ValueError("correct_questions cannot exceed total_questions")
        # INVARIANT: graded Cases are a subset of the selected ones. A larger count would let the
        # leaderboard print "530 / 525 graded", which no run can mean.
        if self.graded_questions is not None and self.graded_questions > self.total_questions:
            raise ValueError("graded_questions cannot exceed total_questions")
        # INVARIANT: a Case that never got a grade cannot be correct, so correct Cases are a
        # subset of graded ones. Compared only when both were sent: each is optional, and absent
        # means "not reported", never 0.
        if (
            self.correct_questions is not None
            and self.graded_questions is not None
            and self.correct_questions > self.graded_questions
        ):
            raise ValueError("correct_questions cannot exceed graded_questions")
        return self


# INVARIANT (OME-894): the only two visibilities there are. A private benchmark stays LISTED in
# the public catalogue and marked (owner decision, 2026-08-24) — participants must be able to find
# it to enter, and the catalogue carries no scores, so listing it leaks nothing.
Visibility = Literal["public", "private"]


#: The saturation verdict words the Engine serves (OME-1455).
#: INVARIANT: value-for-value identical to the Engine's `SATURATION_VERDICTS` in
#: `benchmarks/provenance.py` and the SDK's in `_catalogue_vocabulary.py`; the Engine's
#: `test_the_saturation_verdicts_are_spelled_the_same_on_both_sides` parses this tuple.
SATURATION_VERDICTS: tuple[str, ...] = ("saturated", "open", "unknown")


class PublishedScoreSchema(BaseModel):
    """One published score on the Benchmark's headline metric, with its source (OME-1455).

    A Human Baseline carries `score` and `source_url`; a Frontier Score adds the `model` and
    the `as_of` month. Both are copied from the Engine catalogue, never computed here.

    WHY ``extra="ignore"``, like the block that holds it: pydantic applies each model's OWN
    rule, so a ``forbid`` here is not overridden by the parent's ``ignore`` — one stray key
    inside a stored score object was the same whole-listing 500 the parent had just been
    changed to prevent (second review round on PR 1236).
    """

    model_config = ConfigDict(extra="ignore")

    score: float
    source_url: str
    model: str | None = None
    as_of: str | None = None


class ProvenanceSchema(BaseModel):
    """The Benchmark Provenance block as the Engine declared it (OME-1455).

    Every field is optional: the Engine serves a key only when the Benchmark declares a value,
    and a Benchmark that declares none-published for a fact serves no key for it either. The
    page omits a missing field rather than printing a dash.

    WHY ``extra="ignore"`` on a READ schema, where every other DTO here forbids: this one is
    built from a stored JSON copy, and a key this build does not declare can sit in that copy
    after a Helm rollback (the seed is a post-upgrade hook, so a rollback never reseeds) or
    after a one-sided edit to the seed's reader. ``forbid`` would turn ONE such row into a
    500 on the whole catalogue listing (review finding on PR 1236). Serve the keys this build
    knows.

    INVARIANT: this is the ONE reader of the block, on both sides of the table. The seed cuts
    the block off a catalogue entry through :meth:`from_stored` and the API read rebuilds the
    DTO from the stored copy through the same method, so there is no second class to drift
    from this one (the seed's own copy, pinned to this by field NAME only, let the nested
    ``forbid`` through — second review round on PR 1236).
    """

    model_config = ConfigDict(extra="ignore")

    paper_url: str | None = None
    authors: str | None = None
    citation: str | None = None
    inspect_contributors: list[str] | None = None
    contributors: list[str] | None = None
    homepage_url: str | None = None
    harness_url: str | None = None
    license: str | None = None
    license_note: str | None = None
    content_warning: str | None = None
    human_baseline: PublishedScoreSchema | None = None
    frontier_score: PublishedScoreSchema | None = None
    notebook: str | None = None

    @classmethod
    def from_stored(cls, raw: Mapping[str, Any]) -> ProvenanceSchema | None:
        """Read a block key by key, so one bad key costs itself and never the block.

        A key this build does not declare is skipped; a declared key whose value does not
        validate (a score sent as a string, a list sent as a word) is skipped the same way, and
        a key that validates to None is left out. None, not an empty schema, when nothing
        readable remains: an empty block would read as "checked, none", which is a claim
        nobody made. Whole-block validation would instead raise on the first bad key — and the
        catalogue listing maps every row through this, so one row's bad key was a 500 for
        every board (second review round on PR 1236).

        Args:
            raw: the block as served flat on a catalogue entry (extra keys beside it are
                ignored) or as stored in the ``provenance`` column.

        Returns:
            The readable keys as this schema, or None when there are none.
        """
        kept: dict[str, Any] = {}
        for name in cls.model_fields:
            if name not in raw:
                continue
            try:
                checked = cls.model_validate({name: raw[name]})
            except ValidationError:
                continue
            value: Any = getattr(checked, name)
            if value is not None:
                kept[name] = value
        return cls(**kept) if kept else None


# OME-2159: upper bounds on the Benchmark Overview this board will store and serve. The Engine
# is the authority: it refuses an over-long block where the block is written. These numbers
# only keep another service's text from growing without limit in this copy; a part over its
# bound is dropped here, never rejected with its row.
OVERVIEW_SUMMARY_MAX_CHARS = 160
OVERVIEW_CAVEAT_MAX_CHARS = 200
OVERVIEW_CANARY_MAX_CHARS = 120
OVERVIEW_FACTS_MAX = 4
OVERVIEW_FACT_LABEL_MAX_CHARS = 24
OVERVIEW_FACT_VALUE_MAX_CHARS = 48
OVERVIEW_SECTIONS_MAX = 6
OVERVIEW_SECTION_TITLE_MAX_CHARS = 48
OVERVIEW_POINTS_MAX = 8
OVERVIEW_POINT_MAX_CHARS = 400
OVERVIEW_ANSWER_SENTENCE_MAX_CHARS = 1200
OVERVIEW_EXAMPLE_REPLIES_MAX = 8
OVERVIEW_EXAMPLE_REPLY_MAX_CHARS = 200


def _usable_overview_text(value: str) -> str:
    """Refuse text a reader could not see or the table could not hold.

    Blank text is "non-empty" by length only, and the page would print an empty line for it.
    A NUL character is refused because PostgreSQL rejects it inside a JSON value, so storing
    it would abort the Benchmark's whole seed transaction (the `revision_notes` rule).
    """

    if not value.strip() or "\x00" in value:
        raise ValueError("text must be visible and hold no NUL character")
    return value


_OverviewText = Annotated[str, AfterValidator(_usable_overview_text)]
_OverviewExampleReply = Annotated[_OverviewText, Field(max_length=OVERVIEW_EXAMPLE_REPLY_MAX_CHARS)]


class OverviewFactSchema(BaseModel):
    """One labelled fact of a Benchmark Overview, such as "Graded by: code, exact match"."""

    model_config = ConfigDict(extra="ignore")

    label: _OverviewText = Field(max_length=OVERVIEW_FACT_LABEL_MAX_CHARS)
    value: _OverviewText = Field(max_length=OVERVIEW_FACT_VALUE_MAX_CHARS)


class OverviewSectionSchema(BaseModel):
    """One titled section of a Benchmark Overview: a heading and its bullet points."""

    model_config = ConfigDict(extra="ignore")

    title: _OverviewText = Field(max_length=OVERVIEW_SECTION_TITLE_MAX_CHARS)
    points: list[Annotated[_OverviewText, Field(max_length=OVERVIEW_POINT_MAX_CHARS)]] = Field(
        min_length=1, max_length=OVERVIEW_POINTS_MAX
    )


class OverviewAnswerFormatSchema(BaseModel):
    """How a Candidate must write its answer: one sentence, then accepted and rejected examples."""

    model_config = ConfigDict(extra="ignore")

    sentence: _OverviewText = Field(max_length=OVERVIEW_ANSWER_SENTENCE_MAX_CHARS)
    accepted: list[_OverviewExampleReply] = Field(
        default_factory=list, max_length=OVERVIEW_EXAMPLE_REPLIES_MAX
    )
    rejected: list[_OverviewExampleReply] = Field(
        default_factory=list, max_length=OVERVIEW_EXAMPLE_REPLIES_MAX
    )


class OverviewSchema(BaseModel):
    """The Benchmark Overview as the Engine declared it (OME-2159).

    The reader-facing account of a Benchmark: a summary sentence and labelled sections, plus an
    optional caveat, facts, answer format and canary. The Leaderboard page prints it in place
    of the plain description. Copied from the Engine catalogue, never written here.

    WHY ``extra="ignore"`` on this schema and every schema nested in it, where every other DTO
    here forbids: the same reason as :class:`ProvenanceSchema`. It is built from a stored JSON
    copy, and a key this build does not declare can sit in that copy after a Helm rollback.
    Pydantic applies each model's OWN rule, so one nested ``forbid`` would turn one stray key
    into a 500 on the whole catalogue listing.

    INVARIANT: this is the ONE reader of the block, on both sides of the table. The seed cleans
    a catalogue entry's block through :meth:`from_stored` and the API read rebuilds the DTO from
    the stored copy through the same method.
    """

    model_config = ConfigDict(extra="ignore")

    summary: _OverviewText = Field(max_length=OVERVIEW_SUMMARY_MAX_CHARS)
    sections: list[OverviewSectionSchema] = Field(min_length=1, max_length=OVERVIEW_SECTIONS_MAX)
    caveat: Annotated[_OverviewText, Field(max_length=OVERVIEW_CAVEAT_MAX_CHARS)] | None = None
    facts: list[OverviewFactSchema] | None = Field(default=None, max_length=OVERVIEW_FACTS_MAX)
    answer_format: OverviewAnswerFormatSchema | None = None
    canary: Annotated[_OverviewText, Field(max_length=OVERVIEW_CANARY_MAX_CHARS)] | None = None

    @classmethod
    def from_stored(cls, raw: object) -> OverviewSchema | None:
        """Read a block part by part, so a bad optional part costs itself and never the block.

        Stage 1: anything that is not an object is no block.
        Stage 2: keep each section that validates on its own (a title and 1 to 8 points), up
        to the first 6. No usable section means no block.
        Stage 3: validate the summary beside those sections. A missing, blank or over-long
        summary means no block: the page would have no sentence to lead with, so it falls
        back to the plain description.
        Stage 4: keep each fact that validates on its own, up to the first 4.
        Stage 5: try `caveat`, `answer_format` and `canary` one at a time; one that does not
        validate is left out.

        Worked example: ``{"summary": "All 1,161 puzzles.", "sections": [{"title": "What it
        tests", "points": ["Long puzzles."]}, {"title": "", "points": []}], "facts": "none",
        "canary": 7}`` keeps the summary and the first section; the second section, the
        facts and the canary are dropped.

        WHY never raise: the seed runs this over another service's data, where a raise costs
        the Benchmark its whole catalogue row, and the catalogue listing maps every stored row
        through it, where a raise is a 500 for every board.

        Args:
            raw: the block as served under a catalogue entry's ``overview`` key, or as stored
                in the ``overview`` column. Any type is accepted.

        Returns:
            The usable parts as this schema, or None when the summary or every section is
            unusable.
        """
        # Stage 1: not an object, no block.
        if not isinstance(raw, Mapping):
            return None
        # Stage 2: the usable sections.
        sections: list[OverviewSectionSchema] = _each_readable(
            OverviewSectionSchema, raw.get("sections"), OVERVIEW_SECTIONS_MAX
        )
        # Stage 3: the summary, validated beside the sections already known to be good. An
        # empty section list fails here too (the field needs at least one).
        required: dict[str, Any] = {"summary": raw.get("summary"), "sections": sections}
        try:
            cls.model_validate(required)
        except ValidationError:
            return None
        # Stages 4 and 5: the optional parts.
        return cls.model_validate({**required, **cls._usable_optional_parts(raw, required)})

    @classmethod
    def _usable_optional_parts(
        cls, raw: Mapping[Any, Any], required: dict[str, Any]
    ) -> dict[str, Any]:
        """Collect the optional parts of a block that validate, each tried on its own.

        Args:
            raw: the block being read.
            required: its summary and sections, already validated; each optional part is
                validated beside them because the schema cannot be built without them.

        Returns:
            The usable optional parts by field name; a bad or absent part has no entry.
        """
        kept: dict[str, Any] = {}
        # Stage 4: the usable facts.
        facts: list[OverviewFactSchema] = _each_readable(
            OverviewFactSchema, raw.get("facts"), OVERVIEW_FACTS_MAX
        )
        if facts:
            kept["facts"] = facts
        # Stage 5: the remaining optional parts, one at a time.
        for name in ("caveat", "answer_format", "canary"):
            if name not in raw:
                continue
            try:
                checked: OverviewSchema = cls.model_validate({**required, name: raw[name]})
            except ValidationError:
                continue
            value: Any = getattr(checked, name)
            if value is not None:
                kept[name] = value
        return kept


def _each_readable[ItemT: BaseModel](schema: type[ItemT], raw: object, limit: int) -> list[ItemT]:
    """Keep the items of a stored list that validate on their own, up to the first `limit`.

    A value that is not a list holds no items. An item that does not validate is skipped, so
    one bad fact or section costs itself and never its neighbours.
    """

    if not isinstance(raw, list):
        return []
    readable: list[ItemT] = []
    for item in cast("list[object]", raw):
        try:
            readable.append(schema.model_validate(item))
        except ValidationError:
            continue
    return readable[:limit]


class BenchmarkSchema(BaseModel):
    """Read DTO for benchmarks."""

    model_config = ConfigDict(extra="forbid")

    id: str
    display_name: str
    description: str | None
    # Short editorial line for the portal catalogue's "Focus" column (OME-874). Null when the
    # benchmark ships without one.
    focus: str | None
    dataset_url: str | None
    # WHY exposed: a client comparing its run against the board needs to know which revision
    # the board is registered at, so it can tell a real score gap from an incomparable one.
    revision: str | None
    # WHY exposed (OME-1056): a client that ran a subset needs to see the canonical size to
    # understand why its score is absent from the ranking. None means the board declares no
    # canonical scope and therefore ranks everything.
    case_count: int | None
    # OME-1455: where the Benchmark comes from and the derived saturation verdict, both copied
    # from the Engine catalogue. `provenance` is null when the Engine published no block.
    # `saturation` is the Engine's word ("unknown" is itself a verdict: no frontier score
    # recorded); it is null when this board holds NO verdict — a pre-migration row, an Engine
    # that predates the field, or a value outside the verdict vocabulary, which the seed
    # stores as null rather than invent "unknown" on the Engine's behalf.
    provenance: ProvenanceSchema | None
    saturation: str | None
    # OME-2159: the Benchmark Overview (summary, sections, optional caveat, facts, answer format
    # and canary), copied from the Engine catalogue. Null when the Engine published no usable
    # block; the page then shows the plain `description`.
    overview: OverviewSchema | None
    visibility: Visibility
    created_at: datetime


class ScoreRankingNotice(BaseModel):
    """Why a successfully persisted score will not enter the current ranking.

    AIDEV-NOTE: "the current ranking", literally. This is for a row that is stored and readable
    but ABSENT FROM THE RANKED BOARD. It is not a general "something about this row is off"
    channel, and widening it to one costs the type its meaning.

    An unpriced run (OME-822, `run_cost_status` of `partial` or `unavailable`) deliberately does
    NOT use this, and `OME-1251` D2's original wording — which said it would — was withdrawn for
    that reason. Such a row DOES rank: its score is known and not in doubt. It is absent only
    from the Pareto frontier and the other surfaces that read cost as a number. Giving it a
    notice here would assert something false about it on every read.

    `run_cost_status` already travels on `ScoreSchema`, so the client is told why its cost is
    missing without a second, worse-shaped carrier. Note also that the two fields below are
    revision-specific and required — a member added for any other reason would have to make
    them optional, which weakens the shape for the one case that does belong here.
    """

    model_config = ConfigDict(extra="forbid")

    code: Literal["benchmark_revision_mismatch"]
    submitted_benchmark_revision: str | None
    registered_benchmark_revision: str


class ScoreSchema(BaseModel):
    """Read DTO for a score and the successful submission receipt."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    version: int
    benchmark_id: str
    # WHY: the Engine benchmark revision this score was measured against, resolved from either
    # wire shape by the store. Null for imported baselines and rows predating OME-775.
    benchmark_revision: str | None
    spec_id: str
    url4_expression: str
    submitted_by: SubmittedBy
    variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    authors: Authors = None
    # FEATURE: OME-1307 — the paper link and the time `authors` or `paper_url` last changed.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT, for exactly the reason `models` below records. This schema
    # feeds the private JSONL export whose bytes authorize a purge; `"paper_url": null` on every
    # legacy row would change every export saved before these fields existed.
    #
    # INVARIANT: null `metadata_updated_at` means "never edited". Only a CHANGE sets it.
    paper_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    metadata_updated_at: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # FEATURE: OME-1596 — author and paper metadata, as stored.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT, for the reason `paper_url` records: the private JSONL export
    # hashes these bytes, and no row without metadata may gain `"authors_metadata": null`.
    # INVARIANT: public JSON keys `authors_metadata` by the published author name (the serializer
    # below); Python mode, which the staff export dumps, keeps the full addresses.
    # INVARIANT: `paper_metadata` reads with `url` filled from `paper_url` (the validator below), so
    # a client sees one object; a row that never stored an object reads without one.
    authors_metadata: dict[str, dict[str, Any]] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Metadata about each credited author. Public reads key each entry by the name the "
            "author has in the published `authors` list (the email's local part, or the full "
            "address when two authors share one); the staff export keeps full addresses. "
            "Absent when never set."
        ),
    )
    paper_metadata: dict[str, Any] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Metadata about the paper, with `url` filled from `paper_url`. Absent when never set, "
            "even if `paper_url` is."
        ),
    )
    # FEATURE: OME-1181 — the declared candidate model routes, for classification.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT, like `ranking_notice` below and for the same reason.
    # This schema is NOT internal — it is the response model for `POST /scores` and
    # `GET /scores/{id}`, and it also feeds the private JSONL export, whose exact bytes
    # `purge_private_benchmark.export_sha256` hashes to authorize a destructive purge against
    # an operator-supplied digest. Emitting `"models": null` would change every export saved
    # before this field existed, with no underlying row having changed, so a previously
    # certified export could no longer authorize its own purge (review of PR #922).
    #
    # `models` stays off `LeaderboardEntry`, the ranked-board payload (OME-1179 Q2). That
    # decision recorded this schema as internal, which was wrong; the exclusion below is what
    # actually keeps the absent case off the wire.
    models: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)
    submitted_at: datetime
    score: float
    total_questions: int
    # WHY nullable: only binary-graded benchmarks ever had a correctness count; rows
    # submitted after OME-866 carry None unless the client sent one.
    correct_questions: int | None
    # FEATURE: how many of `total_questions` Cases got a grade; the rest failed. EXCLUDED WHEN
    # ABSENT, for exactly the reason `models` above records: the private JSONL export hashes these
    # bytes to authorise a purge, and no legacy row may gain `"graded_questions": null`.
    #
    # INVARIANT: null means "not reported" (an older client, or a row from before the column),
    # never "none failed".
    graded_questions: int | None = Field(default=None, exclude_if=lambda value: value is None)
    ran_with_providers: list[str]
    ran_at_local: datetime | None
    client_name: str | None
    client_version: str | None
    client_platform: str | None
    verified_by_screamingface: bool
    metadata: dict[str, Any] | None
    # FEATURE: OME-323 — manual open/closed correction; None defers to the
    # classification registry. Operator-only, never set via ScoreSubmission.
    openness_override: Literal["open", "closed"] | None = None
    run_cost_usd: RunCostUsd
    # FEATURE: OME-822 / OME-1251 D1 — why this row's cost is absent, when it is.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT, for exactly the reason `models` above records. This schema
    # feeds the private JSONL export whose bytes authorize a purge; emitting
    # `"run_cost_status": null` on every legacy row would change every export saved before this
    # field existed, with no row having changed, and a previously certified export could no
    # longer authorize its own purge.
    #
    # INVARIANT: null here is NOT the same as `unavailable`. Null means the row predates this
    # field — an imported baseline, or a submission from before OME-822. `unavailable` means a
    # client looked and could not determine the cost. Collapsing the two would lose the
    # distinction the Pareto frontier depends on.
    run_cost_status: RunCostStatus | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    # FEATURE: OME-1325 / OME-1251 D5 — what this row's cache hits would have cost.
    #
    # WHY it is exported at all when nothing reads it yet: the private JSONL export is how a
    # board is restored, so a stored-but-unexported column is a column that does not survive a
    # round trip. Phase 2 (`OME-1287`-gated) is what starts RANKING on
    # `run_cost_usd + cache_saved_cost_usd`; the value has to already be in the exports by then.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT, for exactly the reason `models` and `run_cost_status`
    # above record. Emitting `"cache_saved_cost_usd": null` on every legacy row would change
    # every export saved before this field existed, with no row having changed, and a previously
    # certified export could no longer authorize its own purge. That is the `OME-1181` Q2 trap.
    #
    # INVARIANT: null is NOT 0. Null means not reported; 0 means a client looked and the run
    # genuinely saved nothing.
    cache_saved_cost_usd: RunCostUsd = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    # FEATURE: OME-1382 / OME-1251 D7 — the archive-matched saving, as STORED. Excluded when absent
    # for the same export-digest reason as `cache_saved_cost_usd` directly above.
    cache_saved_cost_archive_usd: RunCostUsd = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    # FEATURE: OME-1307 — the frozen copy of the run. EXCLUDED WHEN ABSENT, for exactly the reason
    # `paper_url` and `models` record: the private JSONL export hashes these bytes to authorise a
    # purge, and no legacy row may gain `"capture_status": null`.
    #
    # INVARIANT: a null `capture_status` means "unknown", never `partial`.
    frozen_copy_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    capture_status: CaptureStatus | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    answer_seed: int | None = Field(default=None, exclude_if=lambda value: value is None)
    # FEATURE: OME-1307 / Q29 — the case digest, excluded when absent for the same reason as the
    # copy id above. The score read returns it; a reproduction is compared against it.
    case_digest: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # FEATURE: OME-1307 — recorded reproductions, DERIVED on read (never stored on `scores`). Only
    # `GET /v1/scores/{id}` and `GET /v1/public/scores/{id}` fill them; every other path that
    # builds this DTO leaves the default.
    #
    # INVARIANT: EXCLUDED WHEN ZERO or null, for the reason `paper_url` records. An absent count
    # reads as 0 (K8), so a row with no reproductions serializes as it did before the field: the
    # private JSONL export (whose bytes authorise a purge) and the PATCH and resubmit responses,
    # which never compute the count, do not change.
    reproduction_count: int = Field(
        default=0,
        exclude_if=lambda value: value == 0,
        description=(
            "Recorded reproductions; only `GET /v1/scores/{id}` and "
            "`GET /v1/public/scores/{id}` carry it. Absent: 0."
        ),
    )
    last_reproduced_at: datetime | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Latest reproduction time; only `GET /v1/scores/{id}` and "
            "`GET /v1/public/scores/{id}` carry it."
        ),
    )
    # FEATURE: OME-1909 — on a re-graded row, the score it was re-graded from. Who re-graded it
    # (`Score.regraded_by`, a verified email) is stored but deliberately on NO read schema.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT, for the reason `paper_url` records: an ordinary row's read,
    # and the private JSONL export whose bytes authorise a purge, must not gain
    # `"regraded_from": null`.
    # WHY two aliases: the model's foreign key holds the id as `regraded_from_id` (the score read
    # validates the ORM row directly), while a dict, such as FastAPI's own re-validation of a
    # returned schema, carries it under the published name.
    regraded_from: UUID | None = Field(
        default=None,
        validation_alias=AliasChoices("regraded_from_id", "regraded_from"),
        exclude_if=lambda value: value is None,
        description="The score this row re-grades onto the current revision. Absent otherwise.",
    )
    # WHY exclude None at the MODEL serializer: ScoreSchema also feeds private JSONL exports and
    # GET responses. A submit-time fact must not add `ranking_notice: null` to either, while a
    # mismatch supplied by POST remains visible and documented in the shared schema.
    ranking_notice: ScoreRankingNotice | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def read_the_link_into_paper_metadata(self) -> ScoreSchema:
        # The link is stored once, in `paper_url`; the object a client reads carries it as `url`.
        if self.paper_metadata is not None and self.paper_url is not None:
            self.paper_metadata = {**self.paper_metadata, "url": self.paper_url}
        return self

    @field_serializer("authors_metadata", when_used="json")
    def publish_authors_metadata(
        self, value: dict[str, dict[str, Any]] | None
    ) -> dict[str, dict[str, Any]] | None:
        if value is None:
            return None
        # The credit line the row shows: `authors`, or [submitted_by] when it is null.
        credit_line = (
            self.authors
            if self.authors is not None
            else ([] if self.submitted_by is None else [self.submitted_by])
        )
        return _publish_authors_metadata(value, credit_line)


class StaffScoreExport(ScoreSchema):
    """Database-only JSONL record. Preserve the certified bytes of every active score."""

    withdrawn_at: datetime | None = Field(default=None, exclude_if=lambda value: value is None)


class ScoreMetadataPatch(BaseModel):
    """Body of `PATCH /v1/scores/{id}`: the two fields a submitter may edit after the fact.

    FEATURE: OME-1307 — an ABSENT key means "unchanged" and `paper_url: null` means "clear the
    link"; `model_fields_set` is what tells them apart, so the route must not dump the model with
    defaults. `authors: null` is refused: to go back to the derived credit line, send
    `authors: [submitted_by]`.
    """

    model_config = ConfigDict(extra="forbid")

    variant_note: Annotated[str, Field(min_length=1, max_length=160)] | None = None

    @field_validator("variant_note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or not value.isprintable()):
            raise ValueError("use a single line of plain text")
        return value.strip() if value is not None else None

    authors: Annotated[list[AuthorEmail], Field(min_length=1)] | None = None
    paper_url: PaperUrl | None = None
    # FEATURE: OME-1596 — sent: replaces the whole object; `null`: clears it (`paper_metadata: null`
    # also clears the link); absent: unchanged. Removing an author drops their entry in the store.
    authors_metadata: dict[str, Any] | None = Field(
        default=None,
        description=_AUTHORS_METADATA_RULES
        + " Sent: replaces the whole object; `null`: clears it; absent: unchanged. Removing an "
        "author from `authors` drops their entry in the same edit.",
    )
    paper_metadata: dict[str, Any] | None = Field(
        default=None,
        description=_PAPER_METADATA_RULES
        + " Sent: replaces the whole object, link included (no `url` clears `paper_url`); "
        "`null`: clears the object and `paper_url`; absent: unchanged.",
    )

    @field_validator("authors", mode="before")
    @classmethod
    def refuse_null_authors(cls, value: object) -> object:
        # A FIELD validator (not the model one below) so the 422 points at `body.authors`. It runs
        # only when the key is present, which is exactly the case to refuse.
        if value is None:
            raise ValueError("authors cannot be null; send a list, or omit the key")
        return value

    @field_validator("authors")
    @classmethod
    def validate_distinct_authors(cls, value: list[str] | None) -> list[str] | None:
        return _validate_bounded_authors(value)

    @model_validator(mode="after")
    def validate_one_known_key(self) -> ScoreMetadataPatch:
        if not self.model_fields_set:
            raise ValueError(
                "send at least one of: authors, paper_url, authors_metadata, paper_metadata, "
                "variant_note"
            )
        return self

    @model_validator(mode="after")
    def validate_credit_metadata(self) -> ScoreMetadataPatch:
        problems = _metadata_problems(self.authors_metadata, self.paper_metadata)
        both_sent = {"paper_url", "paper_metadata"} <= self.model_fields_set
        if both_sent and _url_disagreement(self.paper_metadata, self.paper_url):
            problems.append(_URL_DISAGREEMENT)
        _raise_metadata_problems("ScoreMetadataPatch", problems)
        return self


class ScoreMetadataEventSchema(BaseModel):
    """One row of a score's edit log, for its owner only (`GET /v1/scores/{id}/metadata-events`).

    INVARIANT: `authors` here is a plain list, NOT the `Authors` type. That type publishes local
    parts only, which is right for a public read and wrong here: the owner reads the full addresses
    they added or removed. The route is owner-only and `no-store` for that reason.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    edited_by: str
    edited_at: datetime
    source: Literal["patch", "resubmit"]
    old_authors: list[str] | None
    new_authors: list[str] | None
    old_variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    new_variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    old_paper_url: str | None
    new_paper_url: str | None
    # FEATURE: OME-1596 — the metadata objects before and after, as stored (full email keys; no
    # `url`, which is the `paper_url` pair). Excluded when null, so an event about `authors` or
    # `paper_url` alone reads exactly as it did before these columns existed.
    old_authors_metadata: dict[str, Any] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    new_authors_metadata: dict[str, Any] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    old_paper_metadata: dict[str, Any] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    new_paper_metadata: dict[str, Any] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class PinnedCacheSchema(BaseModel):
    """What `GET /v1/public/scores/by-pinned-cache/{frozen_copy_id}` answers.

    The score a copy belongs to.

    FEATURE: OME-1596 (spec section 5) — exactly what the SDK's `evaluate(pinned_cache=...)` needs
    to replay the run and judge the result against the published score. `pinned_cache` is the
    user-facing name of the frozen copy; inside the board it stays `frozen_copy_id`.

    INVARIANT: no copy contents and nothing about who submitted; the copy itself stays in the
    gateway. Served for public boards only.
    """

    model_config = ConfigDict(extra="forbid")

    score_id: UUID
    benchmark_id: str
    benchmark_revision: str | None
    url4_expression: str
    answer_seed: int | None
    score: float
    total_questions: int
    case_digest: str | None
    capture_status: CaptureStatus | None


class SpecHistoryRow(BaseModel):
    """One submission of a spec's history, with only the columns the history route serves.

    WHY a narrow row and not `ScoreSchema` (review round 2, PR 1440): the public history read
    loaded whole rows, url4 expressions and metadata objects included, to publish ten fields.
    `spec_id` stays so a caller can tell which spec a row belongs to.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    spec_id: str
    benchmark_revision: str | None
    score: float
    total_questions: int
    correct_questions: int | None
    submitted_at: datetime
    submitted_by: SubmittedBy
    variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    authors: Authors = None
    # FEATURE: OME-2015 — same field and masking as `LeaderboardEntry.authors_metadata`.
    authors_metadata: dict[str, dict[str, Any]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    verified_by_screamingface: bool
    run_cost_usd: Decimal | None
    run_cost_status: RunCostStatus | None
    cache_saved_cost_usd: Decimal | None
    cache_saved_cost_archive_usd: Decimal | None

    @field_serializer("authors_metadata", when_used="json")
    def publish_authors_metadata(
        self, value: dict[str, dict[str, Any]] | None
    ) -> dict[str, dict[str, Any]] | None:
        if value is None:
            return None
        credit_line = (
            self.authors
            if self.authors is not None
            else ([] if self.submitted_by is None else [self.submitted_by])
        )
        return _publish_authors_metadata(value, credit_line)


class ReproductionClientInfo(ClientInfo):
    """`ClientInfo` with the one field this table stores bounded to its column.

    WHY not bounded on `ClientInfo`: that model is shared with `POST /v1/scores`, whose behaviour
    this change does not alter. `client_version` is `VARCHAR(64)`, and an unbounded value would
    reach PostgreSQL as a DataError and answer 503 for a client error.
    """

    version: Annotated[str, Field(max_length=64)] | None = None


class ValidationErrorItem(BaseModel):
    """One entry of the framework's list-shaped 422 `detail`, for the OpenAPI document."""

    loc: list[str | int]
    msg: str
    type: str


class ValidationErrorResponse(BaseModel):
    """The framework's 422 for a body that fails validation (as opposed to a coded refusal)."""

    detail: list[ValidationErrorItem]


class ReproductionSubmission(BaseModel):
    """Body of `POST /v1/scores/{id}/reproductions`: one exact replay a verified identity records.

    FEATURE: OME-1307 — `score`, `total_questions` and `frozen_copy_id` are compared with the stored
    score by the route (a mismatch is `not_exact`); this DTO only checks their shape.
    """

    model_config = ConfigDict(extra="forbid")

    run_id: Annotated[str, Field(min_length=1, max_length=128)]
    score: ExactScore
    total_questions: int
    frozen_copy_id: FrozenCopyId | None = None
    # FEATURE: OME-1307 / Q29 — compared with the stored digest by the route; never stored here.
    case_digest: CaseDigest | None = None
    client: ReproductionClientInfo


class ReproductionSchema(BaseModel):
    """One recorded reproduction, as the recorder receives it."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    score_id: UUID
    reproduced_by: str
    reproduced_at: datetime
    run_id: str
    frozen_copy_id: str | None
    client_version: str | None


class LeaderboardEntry(BaseModel):
    """Read DTO for a leaderboard row before route rank assignment."""

    model_config = ConfigDict(extra="forbid")

    spec_id: str
    # WHY exposed: the board partitions ranking on this, so a client seeing two rows for one
    # spec needs the revision to know why they are not competing (OME-775). Null for rows that
    # predate the column and for imported baselines.
    benchmark_revision: str | None
    score: float
    total_questions: int
    ran_with_providers: list[str]
    submitted_at: datetime
    submitted_by: SubmittedBy
    variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    authors: Authors = None
    # FEATURE: OME-2015 — published the same way `ScoreSchema.authors_metadata` is: EXCLUDED WHEN
    # ABSENT (a legacy/never-edited row serves exactly the payload it always served), and masked by
    # the author's published name on JSON read, never the raw email (`publish_authors_metadata`
    # below mirrors `_publish_authors_metadata`'s use on `ScoreSchema`).
    authors_metadata: dict[str, dict[str, Any]] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Metadata about each credited author (e.g. `website`, `full_name`). Keyed by the "
            "name the author has in the published `authors` list. Absent when never set."
        ),
    )
    verified_by_screamingface: bool
    url4_expression: str
    # Self-reported and unverifiable: re-running a submission tells us what *we*
    # paid, not what the submitter paid. Exposed so the board can show it, but it
    # must be presented with its provenance and never as a verified figure.
    run_cost_usd: RunCostUsd

    @field_serializer("authors_metadata", when_used="json")
    def publish_authors_metadata(
        self, value: dict[str, dict[str, Any]] | None
    ) -> dict[str, dict[str, Any]] | None:
        if value is None:
            return None
        credit_line = (
            self.authors
            if self.authors is not None
            else ([] if self.submitted_by is None else [self.submitted_by])
        )
        return _publish_authors_metadata(value, credit_line)


class LeaderboardStoreEntry(LeaderboardEntry):
    """Store-only leaderboard row carrying identity across independent projections."""

    source_id: str = Field(exclude=True)
    # FEATURE: how many of `total_questions` Cases got a grade, so a reader of the ranked
    # leaderboard can see a run that failed on some of its Cases. Self-reported, like the score.
    #
    # INVARIANT: EXCLUDED WHEN ABSENT. A row with no count serves the payload it always served;
    # a null or a 0 would read as a claim ("0 graded", "none failed") nobody made.
    #
    # WHY no default: the ranking query is the one read that builds this row and it selects the
    # column, so a query that drops it fails at construction instead of serving every entry as
    # "not reported".
    # AIDEV-NOTE: on the ranked row only. A participant's own rows on a private Benchmark
    # (`list_owned_entries`) and the submission history do not carry it yet.
    graded_questions: int | None = Field(exclude_if=lambda value: value is None)


class BaselineSchema(BaselineObservation):
    """Read DTO for an imported single-model baseline ('line to beat')."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    benchmark_id: str
    model_name: str
    score: float
    source: str
    source_url: str | None
    imported_at: datetime
    last_imported_at: datetime | None = None
    metadata: dict[str, Any] | None
    # WHY: computed from the current board scope and evidence, never accepted from import JSON.
    ranking_eligible: bool = False
    observation_revision: int = 0
    observation_updated_at: datetime | None = None
    # FEATURE: OME-323 — manual open/closed correction, mirrors ScoreSchema's field.
    openness_override: Literal["open", "closed"] | None = None

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_bounded_metadata(value)


class FrontierPoint(BaseModel):
    """One step of the open-share trend (OME-1145, D-L): the frontier's open share at the END of a
    UTC day, emitted only when it differs from the previous point. Replaces OME-323's score-holder
    walk.

    INVARIANT (D-U, amended in review round 1): daily sampling, not per submission. Changes within
    one day collapse to that day's end state, so a share that moves and moves back on the same day
    shows neither move. `at` is the day's last event (a submission or an enrichment), a real
    time. See `frontier.py`'s `FrontierReplay` for why: per-submission replay was quadratic on a
    public endpoint.
    """

    model_config = ConfigDict(extra="forbid")

    # The last event (submission or enrichment) of the day this point summarises.
    at: datetime
    # None when that frontier held nothing classifiable (D-S).
    open_share: float | None
    open_count: int
    closed_count: int


class FrontierResult(BaseModel):
    """What `compute_frontier_openness` returns: the open share of the cost/score Pareto frontier.

    FEATURE: OME-1145 — the "N% open" card. Every field describes ONE population, the full-board
    Pareto frontier the ranked table marks (D-L), so the card cannot contradict the table.

    INVARIANT (D-S): `open_share` is None, never 0.0, when nothing was measured: no frontier
    (`frontier_available` false, D12), an empty one, or one holding only unidentified entries.
    0% asserts a closed frontier; nothing measured asserts nothing.
    """

    model_config = ConfigDict(extra="forbid")

    # False on a board with no registered revision: the table makes no frontier claim there
    # (D12), so neither does the card.
    frontier_available: bool
    # Entries on the frontier, before the unidentified ones are set aside.
    frontier_size: int
    open_count: int
    closed_count: int
    # Frontier entries with no `models` (submitted before OME-1180), excluded from the share.
    unidentified_count: int
    # D4: distinct routes the registry did not recognise, sorted, capped (D-T).
    unrecognised_models: list[str]
    open_share: float | None
    trend: list[FrontierPoint]


class FrontierResponse(FrontierResult):
    """Read DTO for GET /v1/leaderboard/{benchmark_id}/frontier (OME-1145)."""

    benchmark_id: str


class BaselineImportRow(BaselineProvenance):
    """Input DTO for importing a single-model baseline score (e.g. from LMArena /
    Artificial Analysis). Re-importing the same (benchmark_id, model_name, source)
    updates the existing row rather than duplicating it (see BaselineStore).
    """

    model_config = ConfigDict(extra="forbid")

    benchmark_id: str
    model_name: str
    # WHY: strict + no-inf-nan closes a Pydantic v2 laziness gap where JSON true/false
    # coerce to 1.0/0.0 and numeric strings coerce to float, letting malformed source
    # data silently become a plausible-looking score (found in PR review).
    # INVARIANT (OME-866): benchmark-native — an imported baseline ranks against
    # community entries on ONE board, so its score must be on that benchmark's native
    # scale. Any finite number is storable; there is no universal 0..1 range.
    score: Annotated[float, Field(strict=True, allow_inf_nan=False)]
    source: str
    # WHY: this is returned through the public API and a future client will likely
    # render it as a link — restrict to http(s) so a javascript:/data: URI can't
    # become an XSS vector downstream (found in PR review).
    source_url: Annotated[str, Field(max_length=2048)] | None = None
    metadata: dict[str, Any] | None = None

    @field_validator("benchmark_id", "model_name", "source")
    @classmethod
    def validate_identifiers(cls, value: str) -> str:
        if not value:
            raise ValueError("identifier fields must be non-empty")
        return value

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(("http://", "https://")):
            raise ValueError("source_url must start with http:// or https://")
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_bounded_metadata(value)

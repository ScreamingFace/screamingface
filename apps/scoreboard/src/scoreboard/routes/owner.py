"""Management of one submission by its verified submitter (OME-1728)."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, field_validator

from scoreboard.classification.candidate_kind import classify_candidate_kind
from scoreboard.config import Settings
from scoreboard.portal import _resolve_portal_dir
from scoreboard.routes.dependencies import PRIVATE_CACHE_HEADERS, VerifiedIdentity
from scoreboard.routes.metadata_validation import MetadataValidationRoute
from scoreboard.routes.scores import (
    _load_owned_score,
    _score_not_found,
    identity_is_verified,
    patch_score,
)
from scoreboard.scores.models import Score
from scoreboard.scores.schemas import ScoreMetadataPatch, ScoreSchema

router = APIRouter(prefix="/v1/scores", tags=["scores"], route_class=MetadataValidationRoute)


async def _verified_owner_identity(request: Request, identity: VerifiedIdentity) -> str:
    if not identity_is_verified(request.app.state.settings.auth_mode):
        raise HTTPException(
            403, "Submission management requires verified sign-in.", headers=PRIVATE_CACHE_HEADERS
        )
    return identity


OwnerIdentity = Annotated[str, Depends(_verified_owner_identity)]


class OwnerDetails(BaseModel):
    benchmark_id: str
    spec_id: str
    submitted_at: datetime
    authors: list[str]
    paper_url: str | None
    authors_metadata: dict[str, Any] | None
    paper_metadata: dict[str, Any] | None
    is_fusion: bool
    variant_note: str | None


class Withdrawal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def require_confirmation(cls, value: object) -> object:
        if value is not True:
            raise ValueError("Confirm withdrawal of this submission.")
        return value


@router.get("/{score_id}/manage", include_in_schema=False)
async def manage_submission(
    score_id: UUID, request: Request, identity: OwnerIdentity
) -> FileResponse:
    # Return the same shell on an ownership refusal so browser navigation can explain it.
    # It contains no score data. The separate JSON request repeats the ownership check.
    status_code = 200
    try:
        await _load_owned_score(request, score_id, identity)
    except HTTPException as exc:
        if exc.status_code not in (403, 404):
            raise
        status_code = exc.status_code
    directory = _resolve_portal_dir(cast(Settings, request.app.state.settings))
    return FileResponse(
        directory / "manage.html", status_code=status_code, headers=PRIVATE_CACHE_HEADERS
    )


@router.get("/{score_id}/owner-metadata")
async def owner_details(
    score_id: UUID, request: Request, response: Response, identity: OwnerIdentity
) -> OwnerDetails:
    score, _ = await _load_owned_score(request, score_id, identity)
    response.headers.update(PRIVATE_CACHE_HEADERS)
    return OwnerDetails(
        benchmark_id=cast(str, getattr(score, "benchmark_id")),
        spec_id=score.spec_id,
        submitted_at=score.submitted_at,
        authors=score.authors or [identity],
        authors_metadata=score.authors_metadata,
        paper_url=score.paper_url,
        paper_metadata=score.paper_metadata,
        is_fusion=classify_candidate_kind(score.metadata) == "fusion",
        variant_note=score.variant_note,
    )


@router.patch("/{score_id}/manage")
async def edit_submission(
    score_id: UUID,
    patch: ScoreMetadataPatch,
    request: Request,
    response: Response,
    identity: OwnerIdentity,
) -> ScoreSchema:
    response.headers.update(PRIVATE_CACHE_HEADERS)
    return await patch_score(score_id, patch, request, response, identity)


@router.delete("/{score_id}", status_code=204)
async def withdraw_submission(
    score_id: UUID, confirmation: Withdrawal, request: Request, identity: OwnerIdentity
) -> Response:
    # A conditional update keeps the first confirmation time on double clicks and retries.
    changed = await Score.filter(
        id=score_id, submitted_by=identity, withdrawn_at__isnull=True
    ).update(withdrawn_at=datetime.now(UTC))
    if not changed and not await Score.exists(
        id=score_id, submitted_by=identity, withdrawn_at__isnull=False
    ):
        await _load_owned_score(request, score_id, identity)
        raise _score_not_found()
    return Response(status_code=204, headers=PRIVATE_CACHE_HEADERS)

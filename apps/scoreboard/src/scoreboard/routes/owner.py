"""Management of one submission by its verified submitter (OME-1728)."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, field_validator
from tortoise.exceptions import OperationalError

from scoreboard.routes.dependencies import PRIVATE_CACHE_HEADERS, VerifiedIdentity
from scoreboard.routes.metadata_validation import MetadataValidationRoute
from scoreboard.routes.scores import (
    STORE_UNAVAILABLE_DETAIL,
    _load_owned_score,
    _score_not_found,
    identity_is_verified,
)
from scoreboard.scores.models import Score

router = APIRouter(prefix="/v1/scores", tags=["scores"], route_class=MetadataValidationRoute)


async def _verified_owner_identity(request: Request, identity: VerifiedIdentity) -> str:
    if not identity_is_verified(request.app.state.settings.auth_mode):
        raise HTTPException(
            403, "Submission management requires verified sign-in.", headers=PRIVATE_CACHE_HEADERS
        )
    return identity


OwnerIdentity = Annotated[str, Depends(_verified_owner_identity)]


class Withdrawal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def require_confirmation(cls, value: object) -> object:
        if value is not True:
            raise ValueError("Confirm withdrawal of this submission.")
        return value


@router.delete("/{score_id}", status_code=204)
async def withdraw_submission(
    score_id: UUID, confirmation: Withdrawal, request: Request, identity: OwnerIdentity
) -> Response:
    """Withdraw this submission from public views and retain its internal record."""
    # A conditional update keeps the first confirmation time on double clicks and retries.
    try:
        changed = await Score.filter(
            id=score_id, submitted_by=identity, withdrawn_at__isnull=True
        ).update(withdrawn_at=datetime.now(UTC))
        if not changed and not await Score.exists(
            id=score_id, submitted_by=identity, withdrawn_at__isnull=False
        ):
            await _load_owned_score(request, score_id, identity)
            raise _score_not_found()
    except OperationalError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            STORE_UNAVAILABLE_DETAIL,
            headers=PRIVATE_CACHE_HEADERS,
        ) from exc
    return Response(status_code=204, headers=PRIVATE_CACHE_HEADERS)

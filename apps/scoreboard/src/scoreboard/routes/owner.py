"""Management of one submission by its verified submitter (OME-1728)."""

from typing import Annotated, Literal
from uuid import UUID

from asyncpg import DeadlockDetectedError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, field_validator
from tortoise.exceptions import OperationalError

from scoreboard.routes.dependencies import PRIVATE_CACHE_HEADERS, VerifiedIdentity
from scoreboard.routes.metadata_validation import MetadataValidationRoute
from scoreboard.routes.scores import (
    OWNER_ONLY_RESPONSES,
    STORE_UNAVAILABLE_DETAIL,
    _load_owned_score,
    _score_not_found,
    identity_is_verified,
)
from scoreboard.scores.withdrawal import withdraw_run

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


# A withdrawal never conflicts: a repeat answers 204 again (`withdraw_run`).
WITHDRAW_RESPONSES = {
    code: response
    for code, response in OWNER_ONLY_RESPONSES.items()
    if code != status.HTTP_409_CONFLICT
}


@router.delete("/{score_id}", status_code=204, responses=WITHDRAW_RESPONSES)
async def withdraw_submission(
    score_id: UUID, confirmation: Withdrawal, request: Request, identity: OwnerIdentity
) -> Response:
    """Withdraw this run from public views and rankings, keeping its internal records.

    The run is the named score, the score it was re-graded from and every re-grade of that
    original: all of them are withdrawn together. A repeat answers 204 again.
    """
    # The run's whole family is withdrawn; a repeat keeps the first confirmation time.
    try:
        if not await withdraw_run(score_id, identity):
            await _load_owned_score(request, score_id, identity, identity_only=True)
            raise _score_not_found()
    except (OperationalError, DeadlockDetectedError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            STORE_UNAVAILABLE_DETAIL,
            headers=PRIVATE_CACHE_HEADERS,
        ) from exc
    return Response(status_code=204, headers=PRIVATE_CACHE_HEADERS)

"""Discovery for flat, Engine-owned executable Benchmark resources."""

from __future__ import annotations

import json
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import APIRouter, FastAPI, Header, Path, Query, Request
from fastapi.responses import JSONResponse, Response

from screamingface_engine.auth import ProblemException
from screamingface_engine.benchmarks import BenchmarkRegistry
from screamingface_engine.benchmarks.case_ids import (
    CASE_PARITY,
    CaseIdRefusal,
    CaseIdRow,
    map_dataset_ids,
    requested_dataset_ids,
)
from screamingface_engine.benchmarks.selection import MAX_SELECTED_CASE_IDS, CaseSelection
from screamingface_engine.rest.capped_body import BodyTooLarge, capped_body
from screamingface_engine.rest.conditional import conditional_json_response

router = APIRouter()

#: The dataset-id lookup's body cap, checked before any JSON parsing (PR #2327 review).
#: WHY 1 MiB: no per-id length cap exists, so it is sized for MAX_SELECTED_CASE_IDS (1,000) ids
#: of 1,000 characters each: 1,000 x (1,000 + 2 quotes) + 999 x 2 (", ") + 19 (the
#: ``{"dataset_ids": [`` ``]}`` envelope) = 1,004,017 bytes <= 1,048,576. The longest committed
#: dataset id today is 36 characters (SeqQA UUIDs).
MAX_CASE_IDS_BODY_BYTES: int = 1024 * 1024


def _registry(request: Request) -> BenchmarkRegistry:
    return request.app.state.benchmarks


def install_benchmark_assets_root(app: FastAPI, root: FilePath | None) -> None:
    """Tell the dataset-id lookup where this Engine holds prepared bundles (OME-1821).

    None (the hosted control plane, which holds none) keeps the lookup on the committed table.
    WHY app state set by the composition root: ``create_app`` takes no asset root, and only
    the composition knows the env that declares one.
    """

    app.state.benchmark_assets_root = root


def _benchmark_assets_root(request: Request) -> FilePath | None:
    root: FilePath | None = getattr(request.app.state, "benchmark_assets_root", None)
    return root


@router.get(
    "/v1/benchmarks",
    tags=["Catalog"],
    summary="List the installed Benchmarks",
)
async def list_benchmarks(
    request: Request,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> Response:
    # INVARIANT (OME-1714): this listing is the one root every catalogue reader uses (the SDK's
    # `sf.benchmarks.list()`, the Scoreboard seed), so an Unlisted Benchmark skipped here is off
    # every public index. `get_benchmark` below still serves it by id — unlisted, not removed.
    return conditional_json_response(
        {
            "object": "list",
            "data": [
                benchmark.catalog_entry()
                for benchmark in _registry(request)
                if not benchmark.unlisted
            ],
        },
        if_none_match,
    )


@router.get(
    "/v1/benchmarks/{benchmark_id}",
    tags=["Catalog"],
    summary="Fetch one Engine-owned Benchmark expression",
)
async def get_benchmark(
    request: Request,
    benchmark_id: Annotated[str, Path(description="An explicit installed Benchmark id.")],
    limit: Annotated[int | None, Query(ge=1, description="Exact selected case count.")] = None,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> Response:
    benchmark = _registry(request).get(benchmark_id)
    if benchmark is None:
        raise ProblemException(
            status=404,
            title="Unknown benchmark",
            detail=f"no Benchmark is installed under {benchmark_id!r}",
        )
    if limit is not None and limit > benchmark.case_count:
        raise ProblemException(
            status=422,
            title="Invalid benchmark selection",
            detail=f"limit must be between 1 and {benchmark.case_count} for {benchmark.id!r}",
        )
    return conditional_json_response(benchmark.resource(limit), if_none_match)


_SELECTION_BODY: dict[str, object] = {
    "required": True,
    "content": {
        "application/json": {
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["cases"],
                "properties": {
                    "cases": {
                        "type": "array",
                        "items": {"type": "integer", "minimum": 1},
                        "minItems": 1,
                        "maxItems": MAX_SELECTED_CASE_IDS,
                        "uniqueItems": True,
                        "description": "Case ids: positions in the pinned order, 1..case_count.",
                    }
                },
            },
            "example": {"cases": [3, 17, 42]},
        }
    },
}


@router.post(
    "/v1/benchmarks/{benchmark_id}/selection",
    tags=["Catalog"],
    summary="Fetch one Benchmark expression for a fixed list of Case ids",
    openapi_extra={"requestBody": _SELECTION_BODY},
)
async def select_benchmark_cases(
    request: Request,
    benchmark_id: Annotated[str, Path(description="An explicit installed Benchmark id.")],
) -> Response:
    """The resource whose recipe serves and grades only the posted Case ids (OME-1739).

    FEATURE (OME-1739): a researcher's development and held-out sets, e.g. ``[3, 17, 42]``.
    WHY a body, not a query string: a 40-id list stays readable and out of access logs.
    The resource echoes ``selected_case_ids`` so the SDK can refuse an Engine that ignored it.

    INVARIANT: the recipe is written from the checked integers (``CaseSelection``), never from
    the client's text, so nothing the client sends can reach the recipe as written.
    """

    benchmark = _registry(request).get(benchmark_id)
    if benchmark is None:
        raise ProblemException(
            status=404,
            title="Unknown benchmark",
            detail=f"no Benchmark is installed under {benchmark_id!r}",
        )
    try:
        body: object = await request.json()
        if not isinstance(body, dict) or set(body) != {"cases"}:
            raise ValueError('the body must be {"cases": [<Case id>, ...]}')
        cases: object = body["cases"]
        if not isinstance(cases, list):
            raise ValueError('"cases" must be a list of Case ids')
        selection: CaseSelection = CaseSelection.of(cases).require_within(benchmark.case_count)
    except ValueError as exc:  # json.JSONDecodeError is a ValueError
        raise ProblemException(
            status=422,
            title="Invalid benchmark selection",
            detail=f"{benchmark.id!r}: {exc}",
        ) from None
    # WHY no ETag or public cache header: a POST answer is per request, never a shared copy.
    return JSONResponse(benchmark.resource(cases=selection))


_CASE_IDS_BODY: dict[str, object] = {
    "required": True,
    "content": {
        "application/json": {
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["dataset_ids"],
                "properties": {
                    "dataset_ids": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                        "minItems": 1,
                        "maxItems": MAX_SELECTED_CASE_IDS,
                        "uniqueItems": True,
                        "description": "The dataset's own question ids, as the dataset names them.",
                    }
                },
            },
            "example": {"dataset_ids": ["1355683c-1d8b-4a4c-a3c3-2bc5a1fe3e8e"]},
        }
    },
}


@router.post(
    "/v1/benchmarks/{benchmark_id}/case-ids",
    tags=["Catalog"],
    summary=(
        "Map a dataset's own question ids to Case ids, with parity hashes "
        "(prompt_sha256 hashes the input as sealed in cases.json)"
    ),
    openapi_extra={"requestBody": _CASE_IDS_BODY},
)
async def map_benchmark_case_ids(
    request: Request,
    benchmark_id: Annotated[str, Path(description="An explicit installed Benchmark id.")],
) -> Response:
    """Each posted dataset id's Case id and two parity hashes, in request order (OME-1821).

    FEATURE (OME-1821): a researcher who froze a split in the dataset's own ids gets the Case
    ids to pass to ``cases=`` (OME-1739), plus ``prompt_sha256`` and ``choice_order_sha256``
    per Case to check parity, named by ``parity``. ``case_digest`` is the seal the table was
    built for.

    AIDEV-NOTE: ``prompt_sha256`` hashes the Case input as sealed in ``cases.json`` (D3). On a
    ``candidate_input_envelope`` row the Cases route serves that input wrapped in a JSON
    message envelope, so the served bytes differ from the hashed text.

    WHY a committed table and not a bundle file: this route runs on the control plane, which
    has no benchmark assets (D1). INVARIANT: the answer comes from the checked table only.
    REGRESSION (PR #2327 review, finding 2): an Engine that holds the Benchmark's prepared
    bundle answers 409 when the bundle's own table differs from the committed one.
    """

    benchmark = _registry(request).get(benchmark_id)
    if benchmark is None:
        raise ProblemException(
            status=404,
            title="Unknown benchmark",
            detail=f"no Benchmark is installed under {benchmark_id!r}",
        )
    try:
        raw: bytes = await capped_body(request, MAX_CASE_IDS_BODY_BYTES)
    except BodyTooLarge as exc:
        raise ProblemException(status=413, title="Content Too Large", detail=str(exc)) from None
    try:
        body: object = json.loads(raw)
    except ValueError:  # json.JSONDecodeError and UnicodeDecodeError are ValueErrors
        body = None
    try:
        dataset_ids: list[str] = requested_dataset_ids(body)
        if benchmark.case_ids is None:
            raise CaseIdRefusal(409, "this Benchmark declares no dataset-id lookup")
        rows: list[CaseIdRow] = map_dataset_ids(
            benchmark.case_ids, dataset_ids, assets_root=_benchmark_assets_root(request)
        )
    except CaseIdRefusal as exc:
        raise ProblemException(
            status=exc.status,
            title="Invalid dataset ids" if exc.status == 422 else "Dataset ids unavailable",
            detail=f"{benchmark.id!r}: {exc.reason}",
        ) from None
    # WHY no ETag or public cache header: a POST answer is per request, never a shared copy.
    return JSONResponse(
        {
            "object": "list",
            "benchmark": benchmark.id,
            "revision": benchmark.revision,
            "case_digest": benchmark.case_ids.case_digest,
            "parity": CASE_PARITY,
            "data": [row.as_json() for row in rows],
        }
    )


__all__ = ["install_benchmark_assets_root", "router"]

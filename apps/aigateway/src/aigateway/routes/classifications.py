"""POST /v1/classifications — one text classification by a provider's configured classifier.

# FEATURE: hosted BYOM Unit 3 — an account sends a classifier ID and a text; the Gateway calls the
# classifier with that account's own Connection and returns its labels and scores unchanged.
# INVARIANT (spec G6): the chat route's order — body shape, the provider prefix and registry, the
# INVOKE grant, the classifier, credential resolve and authorize through `ProviderAccess`, then
# dispatch under the provider budgets with the shared overload retry. No key is read and nothing
# is sent upstream before every earlier step has passed.
# INVARIANT: the grant precedes the classifier check, so an ungranted caller cannot probe aliases;
# an ungranted or disabled provider is answered exactly as an absent one.
# INVARIANT: no chat module is imported; the credential steps are the same plain port calls.
# INVARIANT (spec G9): neither the global cache nor usage accounting takes part.
# FEATURE (C7): `input` is a text or a `classification-choice-input-v1` object. Its shape is checked
# with the body; after the classifier come its input contracts (`unsupported_input`) and its
# limits (`classifier_limit_exceeded`), both before the credential is read.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from ..core.admission import dispatch_with_budgets
from ..core.auth.middleware import CurrentAccount
from ..core.classification_input import (
    CHOICE_INPUT,
    TEXT_INPUT,
    first_exceeded_limit,
    parse_choice_input,
)
from ..core.endpoint_access import EndpointOperation, permits
from ..core.frozen_copy.headers import (
    CAPTURE_HEADER,
    COPY_HEADER,
    RETRY_AFTER_HEADER,
    STORED_HEADERS_FIELD,
    MalformedCallKey,
    parse_classification_call_key,
    publish_capture_headers,
)
from ..core.frozen_copy.models import STATUS_OPEN, FrozenCopy
from ..core.frozen_copy.store import (
    FrozenCopySealed,
    FrozenCopyStore,
    frozen_copy_store_for,
    log_capture_failure,
)
from ..core.provider_access import Selector, apply_authorization, provider_access_for
from ..core.retry import RetryPolicy, case_insensitive_header, with_overload_retry
from ..tracing import provider_span
from ..unhandled_errors import generic_detail
from .provider_access_http import refusals_as_http, selector_from_request

logger = logging.getLogger(__name__)
router = APIRouter()

_FIELDS = frozenset({"model", "input"})
# The gateway's own status for a caller that left mid-call; no client ever receives it.
_CLIENT_DISCONNECTED = 499
# WHY (OME-1461 owner decision, the same table as chat's `chat_dispatch`, kept here because no chat
# module is imported): a 503 is levelled by origin. The gateway's own admission shedding is
# expected overload volume, so WARNING; an upstream 503 after retries is an outage, so ERROR.
# INVARIANT: allowlist, fail loud; only a named gateway back-pressure code is lowered.
_GATEWAY_BACKPRESSURE_CODES = frozenset({"provider_queue_timeout"})


@router.post("/v1/classifications")
async def create_classification(
    request: Request, current: CurrentAccount, response: Response
) -> dict[str, Any]:
    with refusals_as_http():
        selector = selector_from_request(request)
    model, value = await _model_and_input(request)
    capture = await _begin_capture(request, current.id, model, value)
    try:
        answer = await _classify_live(request, str(current.id), selector, model, value)
    except Exception as exc:
        await capture.record_exception(request, exc)
        raise
    await capture.record(answer, 200)
    response.headers.update(capture.headers)
    return answer


@dataclass(slots=True)
class _Capture:
    outcome: str | None
    target: tuple[FrozenCopyStore, FrozenCopy] | None = None
    snapshot: dict[str, Any] | None = None
    key: tuple[str, int, str, int | None] | None = None

    @property
    def headers(self) -> dict[str, str]:
        return {} if self.outcome is None else {CAPTURE_HEADER: self.outcome}

    async def record(self, body: Any, status: int) -> None:
        if self.target is None or self.key is None:
            return
        store, copy = self.target
        case, occurrence, binding, attempt = self.key
        try:
            await store.capture(
                copy,
                "classify",
                self.snapshot,
                body,
                status,
                case_key=case,
                occurrence=occurrence,
                binding=binding,
                attempt=attempt,
            )
        except FrozenCopySealed:
            self.outcome = "refused"
        except Exception as exc:
            self.outcome = "failed"
            log_capture_failure("classify", exc, copy_id=copy.id)
        else:
            self.outcome = "stored"

    async def record_exception(self, request: Request, exc: Exception) -> None:
        if self.outcome is None:
            return
        if isinstance(exc, HTTPException):
            # WHY: replay keeps the live retry hint, but there is no delivered answer on a 499.
            if exc.status_code != _CLIENT_DISCONNECTED:
                stored: dict[str, Any] = {"detail": exc.detail}
                retry_after = case_insensitive_header(exc.headers, RETRY_AFTER_HEADER)
                if retry_after is not None:
                    stored[STORED_HEADERS_FIELD] = {RETRY_AFTER_HEADER: retry_after}
                await self.record(stored, exc.status_code)
            exc.headers = {**(exc.headers or {}), **self.headers}
        else:
            await self.record({"detail": generic_detail()}, 500)
            publish_capture_headers(request, self.headers)


async def _begin_capture(
    request: Request, account_id: UUID, model: str, value: str | dict[str, Any]
) -> _Capture:
    raw = request.headers.get(COPY_HEADER)
    if raw is None:
        return _Capture(None)  # The consumer reads the absent header as missing.
    try:
        copy_id = UUID(raw)
        key = parse_classification_call_key(request.headers)
    except (ValueError, MalformedCallKey):
        return _Capture("refused")
    try:
        store = frozen_copy_store_for(request.app)
        copy = await store.get(copy_id)
        if copy is None or copy.account_id != account_id or copy.status != STATUS_OPEN:
            return _Capture("refused")
        # INVARIANT: the store sees only the replay request, even if dispatch mutates a choice.
        snapshot = {"model": model, "input": deepcopy(value)}
    except Exception as exc:
        log_capture_failure("classify", exc, copy_id=copy_id)
        return _Capture("failed")
    return _Capture("failed", (store, copy), snapshot, key)


async def _classify_live(
    request: Request, account_id: str, selector: Selector, model: str, value: str | dict[str, Any]
) -> dict[str, Any]:
    provider = model.split("/", 1)[0] if "/" in model else ""
    if not provider:
        raise HTTPException(status_code=400, detail="model must be provider-prefixed")

    plugin = request.app.state.providers.get(provider)
    if plugin is None or not permits(
        request.app, provider, account_id=account_id, operation=EndpointOperation.INVOKE
    ):
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")
    entry = next((e for e in plugin.register_classifiers() if e.model_name == model), None)
    if entry is None:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_model",
                "message": "model is not a configured classifier of this provider",
            },
        )
    _admit_input(value, entry.input_contracts, entry.limits)

    access = provider_access_for(request.app)
    body: dict[str, Any] = {"model": model, "input": value}
    with refusals_as_http():
        target = await access.resolve(account_id, provider, selector, plugin=plugin)
        access.auth_mode(target, plugin)
        authorization = await access.authorize(target, plugin=plugin, provider=provider)
    apply_authorization(body, authorization.headers)
    return await dispatch_classification(request, plugin, provider, body)


async def _model_and_input(request: Request) -> tuple[str, str | dict[str, Any]]:
    """The two body fields; every other shape is refused before any provider is looked up."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        # WHY RecursionError: a small body of deeply nested brackets exhausts the decoder's
        # depth; it is the caller's malformed body, not a server fault.
        raise HTTPException(status_code=400, detail="request body must be valid JSON") from None
    if isinstance(body, dict) and (unknown := sorted(body.keys() - _FIELDS)):
        if not all(_utf8(name) for name in unknown):
            # WHY no names here: the refusal below echoes them, and a JSON `\ud800` escape in a
            # name cannot be written into the UTF-8 answer, so it would fail as a 500.
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "invalid_request",
                    "message": "field names must be valid Unicode text",
                },
            )
        # INVARIANT: a refusal names the unknown fields, never a caller value.
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unsupported_parameters",
                "rejected": {name: "unknown" for name in unknown},
                "message": "a classification takes only a model and an input",
            },
        )
    if isinstance(body, dict) and isinstance(body.get("input"), dict):
        return _model_of(body), _choice_of(body["input"])
    if not (
        isinstance(body, dict)
        and isinstance(body.get("model"), str)
        and isinstance(body.get("input"), str)
    ):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_request",
                "message": "model and input are required strings",
            },
        )
    model, text = body["model"], body["input"]
    if not (_utf8(model) and _utf8(text)):
        # WHY here: a JSON `\ud800` escape decodes to a lone surrogate, which no UTF-8 request
        # can carry; refused later, it would fail at send time as the provider's 502.
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_request",
                "message": "model and input must be valid Unicode text",
            },
        )
    return model, text


def _model_of(body: dict[str, Any]) -> str:
    model = body.get("model")
    if not isinstance(model, str) or not _utf8(model):
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_request", "message": "model must be a valid Unicode string"},
        )
    return model


def _choice_of(value: dict[str, Any]) -> dict[str, Any]:
    choice = parse_choice_input(value)
    if choice is None:
        # INVARIANT: the refusal names the contract, never a caller value or key.
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_request",
                "message": "input object must be a classification-choice-input-v1 choice",
            },
        )
    return choice


def _admit_input(value: str | dict[str, Any], contracts: tuple[str, ...], limits: Any) -> None:
    """Refuse an input the classifier does not take, then one over its declared limits."""
    if (CHOICE_INPUT if isinstance(value, dict) else TEXT_INPUT) not in contracts:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unsupported_input",
                "message": "this classifier does not take this kind of input",
            },
        )
    exceeded = None if limits is None else first_exceeded_limit(value, limits)
    if exceeded is not None:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "classifier_limit_exceeded",
                "limit": exceeded,
                "message": f"input exceeds this classifier's {exceeded}",
            },
        )


def _utf8(value: str) -> bool:
    # INVARIANT: checked as is; nothing is replaced, and the value never reaches the answer.
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


async def dispatch_classification(
    request: Request, plugin: Any, provider: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Run ``plugin.classify`` under the provider budgets and the shared overload retry.

    # INVARIANT: the retry wraps the upstream call only; the credential steps ran once before it.
    # INVARIANT: one record per failed call — provider, code, status and the exception's type
    # name; never a body, the key or the input. An unexpected error is the sanitized 502.
    """
    policy = RetryPolicy.from_settings(request.app.state.settings)
    try:
        with provider_span(provider):
            return await _dispatch(
                request,
                provider,
                lambda: with_overload_retry(lambda: plugin.classify(body), policy=policy),
            )
    except HTTPException as exc:
        _log_failure(provider, exc, type(exc).__name__)
        raise
    except Exception as exc:
        failure = HTTPException(
            status_code=502,
            detail={
                "code": "provider_error",
                "message": "The upstream provider returned an error.",
            },
        )
        _log_failure(provider, failure, type(exc).__name__)
        raise failure from None


async def _dispatch(
    request: Request, provider: str, call: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    try:
        return await dispatch_with_budgets(request, provider, call)
    except asyncio.CancelledError:
        if not getattr(request.state, "provider_disconnect_cancelled", False):
            raise
        work = asyncio.current_task()
        assert work is not None
        # INVARIANT: consume only the disconnect watcher's cancellation; a concurrent shutdown or
        # caller cancellation still reaches the ASGI server.
        if work.uncancel():
            raise
        raise HTTPException(
            status_code=_CLIENT_DISCONNECTED,
            detail={"code": "client_disconnected", "message": "The client disconnected."},
        ) from None


def _log_failure(provider: str, exc: HTTPException, error_type: str) -> None:
    detail: Any = exc.detail
    code = detail.get("code") if isinstance(detail, dict) else None
    if exc.status_code == _CLIENT_DISCONNECTED:
        level = logging.INFO
    elif exc.status_code == 503 and code in _GATEWAY_BACKPRESSURE_CODES:
        level = logging.WARNING
    else:
        level = logging.ERROR if exc.status_code >= 500 else logging.WARNING
    logger.log(
        level,
        "classification failed provider=%s code=%s status=%d type=%s",
        provider,
        code if isinstance(code, str) else "unclassified",
        exc.status_code,
        error_type,
    )

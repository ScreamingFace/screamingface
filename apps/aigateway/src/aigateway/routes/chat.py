"""POST /v1/chat/completions — resolves provider access and dispatches via LiteLLM.

Credentials come from ONE place: the ``core.provider_access`` port (OME-1207, A2 of
OME-1138). This route resolves a ``CredentialTarget``, derives the auth mode and authorizes
through that port; it never reads a Connection row or a pair marker itself. Its typed refusals
become HTTP through the single edge table in ``provider_access_http``.

INVARIANT (OME-1323, D2): request parameters are the caller's. The route reads no stored
defaults and merges nothing into the body — system instructions arrive as
system-role messages — so the cache key and the dispatch both describe exactly what the
caller sent.

The remaining helper seams are sibling modules (OME-428 Phase 1 split): ``chat_dispatch``
(backpressure, error mapping, streaming) and ``chat_cache_stage`` (the global cache's
route-facing stage). This module keeps only the router and the request orchestration.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from litellm.exceptions import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
    UnprocessableEntityError,
    UnsupportedParamsError,
)

from ..core.auth.middleware import CurrentAccount
from ..core.auth_types import AuthMode
from ..core.blob_refs import (
    BlobUnknown,
    RunFiles,
    checked_run_files,
    key_form,
    logged_blob_unknown,
    refuse_over_dispatch_budget,
)
from ..core.content_parts import check_input_modalities, provider_media_refusal
from ..core.credential_blob import DispatchObservation
from ..core.dispatch_budget import DispatchHold
from ..core.endpoint_access import EndpointOperation, permits
from ..core.frozen_copy.headers import (
    CAPTURE_HEADER,
    COPY_HEADER,
    RETRY_AFTER_HEADER,
    STORED_HEADERS_FIELD,
    MalformedCallKey,
    parse_call_key,
    publish_capture_headers,
)
from ..core.frozen_copy.models import STATUS_OPEN, FrozenCopy
from ..core.frozen_copy.store import (
    FrozenCopySealed,
    FrozenCopyStore,
    frozen_copy_store_for,
    log_capture_failure,
)
from ..core.media_intake import refuse_remote_media
from ..core.model_capabilities import routed_model_modality_evidence
from ..core.parameter_projection import (
    IncompatibleParametersError,
    UnsupportedParametersError,
    classify_and_project_chat_parameters,
)
from ..core.plugin_base import ProviderPluginBase
from ..core.provider_access import (
    CredentialTarget,
    ProviderAccess,
    Selector,
    apply_authorization,
    operational_access_for,
    provider_access_for,
)
from ..core.provider_error_text import credential_values
from ..core.registry import ProviderRegistry
from ..core.request_cache.global_controls import GlobalCacheControls
from ..core.request_cache.reference_digest import ReferencedFileLookup, UnknownBlobReference
from ..core.request_hardening import chat_body_shape_error, prepare_ingress_body
from ..core.retry import case_insensitive_header
from ..core.upstream_attempts import with_observed_litellm_client
from ..unhandled_errors import generic_detail
from .blobs import RUN_TOKEN_HEADER
from .chat_accounting import (
    accounting_handler,
    attach_hit_metadata,
    attach_success_metadata,
    begin_accounting,
    bound_dispatch,
    dispatch_body_with_accounting,
    finalize_provider_evidence,
    note_conversion_failure,
    note_dispatch_failure,
)
from .chat_cache_stage import (
    GlobalCacheOutcome,
    global_cache_headers,
    look_up_global_cache,
    set_global_cache_headers,
    store_global_response,
)
from .chat_dispatch import (
    CLIENT_DISCONNECTED_STATUS,
    _dispatch_with_backpressure,
    _litellm_http_exception,
    _record_dispatch_success,
    _safe_dispatch_failure_response,
    _stream,
    _supports_operational_outcome_classification,
    _unknown_provider_exception,
    convert_provider_response,
)
from .provider_access_http import refusals_as_http, selector_from_request

logger = logging.getLogger(__name__)
router = APIRouter()


async def _resolve_credential_target(
    access: ProviderAccess,
    *,
    app: Any,
    account_id: str,
    provider: str,
    selector: Selector,
    plugin: Any,
) -> tuple[CredentialTarget, AuthMode]:
    """Ops 2–3: the one target this selector names, and the mode it is matched against.

    # INVARIANT: both refusals render through the ONE edge table, so the 404/409/401 bodies
    # and the 400 for an undeclared mode stay byte-identical to the pre-port route.
    # INVARIANT (hosted BYOM): this runs only on a cache miss or bypass, which needs a NEW
    # upstream call, so the endpoint grant is checked here, before any credential is resolved.
    # A hit is served earlier to every account: the shared cache has no grant gate. A denial
    # answers with the unknown-provider refusal; with the cache on, a denied miss still reports
    # `miss`, since the lookup ran first, and published cache entries name the endpoint anyway.
    """
    if not permits(app, provider, account_id=account_id, operation=EndpointOperation.INVOKE):
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")
    with refusals_as_http():
        target = await access.resolve(account_id, provider, selector, plugin=plugin)
        return target, access.auth_mode(target, plugin)


async def _authorize_and_seal(
    access: ProviderAccess,
    target: CredentialTarget,
    *,
    plugin: Any,
    provider: str,
    body: dict[str, Any],
) -> None:
    """Op 4 plus the pure sealing step.

    # INVARIANT: every storage side effect of authorization (strategy build and refresh,
    # error marking, session invalidation, the Connection last-used touch) is the port's;
    # writing the returned headers into the body is the only part the route owns.
    """
    with refusals_as_http():
        authorization = await access.authorize(target, plugin=plugin, provider=provider)
    apply_authorization(body, authorization.headers)


async def _dispatch_and_finalize_accounting(
    request: Request,
    *,
    plugin: Any,
    provider: str,
    body: dict[str, Any],
    accounting: Any,
    account_id: str,
    target: CredentialTarget,
    observation: DispatchObservation | None = None,
    files: RunFiles | None = None,
) -> Any:
    """Dispatch once through the provider and finalize any observed accounting evidence.

    ``files`` (OME-1970): the request's Case files by blob reference; each is swapped for its
    stored file inside the upstream slot, and the call holds its resolved size in the byte budget
    from before that slot until its failure, if any, has been handled (PR 6).

    Stages, in execution order:

    1. Open the **byte hold**, the exit stack the call's budget bytes are entered on
       (`DispatchHold.release_with`), so this function, not the dispatch layer, says when they
       are given back.
    2. Dispatch (`_dispatch_with_backpressure`). On a provider failure, classify it, finalize
       the accounting and render the gateway's own error, all with the bytes still held. A
       cancellation closes the send still open and is raised again as it is.
    3. Detach that error from the provider's exception (`_detached`) and leave the except block,
       so nothing references the provider's exception any more.
    4. Close the byte hold: the bytes go back only now, then the error is raised.
    5. On success, render and finalize the answer.

    The file leases are not this function's to end: the caller still reads the sent files after
    it returns (the frozen-copy capture), so they end when `chat_completions` does
    (`_sent_file_leases`).

    WHY stages 2-4 (review of #2164): the provider's exception, its traceback frames and a
    LiteLLM exception's ``request`` (an ``httpx.Request`` whose content is the encoded body) all
    hold the resolved body, up to 30,000,000 bytes and its copies. Giving the bytes back when the
    dispatch raised let a second full-budget call in while a slow failure handler kept the first
    body alive. Example: budget 30,000,000 full with one call that the provider fails; while its
    failure is being recorded the budget still holds 30,000,000, and the next 30,000,000-byte call
    is granted only after the first call's body can be collected.
    """
    dispatch_body = dispatch_body_with_accounting(body, accounting, accounting_handler(request))
    # FEATURE (contract C7): an unaccounted LiteLLM dispatch gets the attempt handler, so every
    # physical send reaches the attempt header; an accounted one already carries a handler.
    dispatch_body = with_observed_litellm_client(
        dispatch_body,
        plugin=plugin,
        handler=getattr(request.app.state, "upstream_attempts_handler", None),
    )
    on_dispatch = accounting.note_dispatch if accounting is not None else None
    failure: HTTPException | None = None
    # Stage 1 — the byte hold.
    async with AsyncExitStack() as byte_hold:
        swap: dict[str, Any] = {}
        # WHY only when there are references: an inline call's dispatch is called exactly as before.
        if files is not None:
            swap = {
                "in_slot": files.inline,
                "hold": DispatchHold(
                    files.resolved_bytes, keep=files.stored_keys(), release_with=byte_hold
                ),
            }
        # Stage 2 — dispatch; a failure is handled with the bytes held.
        try:
            with bound_dispatch(accounting):
                provider_response = await _dispatch_with_backpressure(
                    request, plugin, provider, dispatch_body, on_dispatch=on_dispatch, **swap
                )
        except asyncio.CancelledError as exc:
            # WHY (review of #2215): a cancellation (the server shutting down, the caller's task
            # cancelled) is not an `Exception`, so no arm below sees it, and no response hook
            # ever fires for the send it interrupted. That send stayed open, and an open send
            # holds its request, body included, for as long as the collector lives: seconds to
            # minutes after the call (see `_PendingSend.request_ref`).
            # INVARIANT: the cancellation itself is raised again unchanged; this arm only closes
            # the open send.
            note_dispatch_failure(accounting, exc)
            raise
        except BlobUnknown as exc:
            # WHY not the dispatch-failure funnel below: nothing reached the provider, so there is
            # no provider failure to classify, and no credential may be marked for a missing file.
            # Its warning line was written where it was raised (`RunFiles.inline`).
            finalize_provider_evidence(
                accounting, plugin=plugin, request_body=body, final_response=None
            )
            failure = exc
        except HTTPException as exc:
            if getattr(exc, "aigw_response_conversion_error", False):
                note_conversion_failure(accounting)
            else:
                note_dispatch_failure(
                    accounting,
                    exc,
                    provider_error_after_response=bool(
                        getattr(exc, "aigw_provider_body_error", False)
                    ),
                )
            finalize_provider_evidence(
                accounting, plugin=plugin, request_body=body, final_response=None
            )
            failure = await _safe_dispatch_failure_response(
                request,
                _media_refusal_or(exc, body, provider),
                plugin=plugin,
                provider=provider,
                account_id=account_id,
                target=target,
                observation=observation,
            )
        except (
            RateLimitError,
            UnsupportedParamsError,
            BadRequestError,
            AuthenticationError,
            PermissionDeniedError,
            NotFoundError,
            UnprocessableEntityError,
            InternalServerError,
            APIError,
            APIConnectionError,
            ServiceUnavailableError,
            Timeout,
        ) as exc:
            note_dispatch_failure(accounting, exc)
            finalize_provider_evidence(
                accounting, plugin=plugin, request_body=body, final_response=None
            )
            failure = await _safe_dispatch_failure_response(
                request,
                _media_refusal_or(
                    _litellm_http_exception(exc, forbidden=credential_values(body)), body, provider
                ),
                plugin=plugin,
                provider=provider,
                account_id=account_id,
                target=target,
                observation=observation,
                error_type=type(exc).__name__,
            )
        except Exception as exc:
            # WHY (OME-428 third-review blocker B): the two branches above enumerate
            # the curated HTTPException and the KNOWN litellm exception families. Any
            # OTHER escape (a RuntimeError, a ValueError, a new litellm type, a
            # malformed-conversion error) must still render a sanitized status — never
            # an uncontrolled ASGI 500 whose traceback leaks the raw provider
            # message/prompt.
            # INVARIANT: an unclassified exception always yields a fixed sanitized
            # 502 `provider_error`; arbitrary attributes/chains are not trusted and
            # cannot trigger credential invalidation.
            # OME-968: the class name rides into the ONE terminal record the funnel below emits.
            error_type = type(exc).__name__
            note_dispatch_failure(accounting, exc)
            finalize_provider_evidence(
                accounting, plugin=plugin, request_body=body, final_response=None
            )
            failure = await _safe_dispatch_failure_response(
                request,
                _unknown_provider_exception(),
                plugin=plugin,
                provider=provider,
                account_id=account_id,
                target=target,
                observation=observation,
                error_type=error_type,
            )
        # Stage 3 — out of the except block, the provider's exception is unreferenced; the
        # gateway's own error keeps no link to it.
        if failure is not None:
            failure = _detached(failure)
    # Stage 4 — the byte hold closed above: the bytes are back. Now raise.
    if failure is not None:
        raise failure

    # Stage 5 — the answer.
    try:
        result = convert_provider_response(provider_response, accounting, provider=provider)
    except HTTPException:
        finalize_provider_evidence(
            accounting, plugin=plugin, request_body=body, final_response=None
        )
        raise

    await _record_dispatch_success(
        request,
        plugin=plugin,
        provider=provider,
        account_id=account_id,
        target=target,
        observation=observation,
    )

    finalize_provider_evidence(
        accounting,
        plugin=plugin,
        request_body=body,
        final_response=result if isinstance(result, dict) else None,
    )
    return result


def _detached(exc: HTTPException) -> HTTPException:
    """``exc`` with no link to the exception it replaced: no cause, no context, no traceback.

    WHY (review of #2164): ``raise ... from None`` clears ``__cause__`` and hides the context,
    but implicit chaining still sets ``__context__`` to the provider's exception, whose traceback
    frames and ``request`` hold the resolved body; and a gateway error re-raised as is keeps the
    traceback of the frames that built that body. Cleared, the body is collectable once the except
    block ends, before the byte budget gives its bytes back.
    """
    exc.__cause__ = None
    exc.__context__ = None
    exc.__suppress_context__ = True
    return exc.with_traceback(None)


def _media_refusal_or(exc: HTTPException, body: dict[str, Any], provider: str) -> HTTPException:
    """A provider's 415 on a request carrying image/file parts, as the content-part refusal.

    OME-1946: anything else — including a 415 on a text-only request — is ``exc`` unchanged.
    The status read is the already-sanitized one, so a malformed upstream status never maps.
    """
    refusal = provider_media_refusal(exc.status_code, body.get("messages"), provider=provider)
    return exc if refusal is None else refusal


def _error_view(exc: Exception) -> tuple[int, Any]:
    """The status and detail a client receives for an exception that ends a captured call.

    INVARIANT: each branch mirrors what the app renders for that exception, so a frozen copy
    replays the error a live call produced. ``HTTPException`` is its own status and detail;
    anything else is the fixed sanitized 500 of ``unhandled_errors`` (never the exception's
    message).
    """
    if isinstance(exc, HTTPException):
        return exc.status_code, exc.detail
    return 500, generic_detail()


class _Capture:
    """One chat call's frozen-copy capture (OME-1307, design §4.2).

    # INVARIANT: best effort. Nothing here raises into the route: a failed insert, an unreadable
    # copy or a body that cannot be stored becomes the ``failed`` outcome, and the call is served
    # exactly as it would be without the header.
    # INVARIANT: a caller that sent no header gets an inert capture: no outcome, no header, no
    # insert, and no change to any exception it passes through.
    """

    def __init__(
        self,
        store: FrozenCopyStore,
        request: dict[str, Any],
        copy_row: FrozenCopy | None,
        outcome: str | None,
        *,
        attempt: int | None = None,
        case_key: str = "",
        occurrence: int = 0,
        files: ReferencedFileLookup | None = None,
    ) -> None:
        self._store = store
        # OME-1970: given only for a request in key form (`blob_refs.key_form`); see `capture`.
        self._files = files
        self._request = request
        self._copy = copy_row
        self._attempt = attempt
        self._case_key = case_key
        self._occurrence = occurrence
        self.outcome = outcome

    @property
    def headers(self) -> dict[str, str]:
        """The response header; empty for a caller that sent no ``X-AIGW-Frozen-Copy``."""
        return {} if self.outcome is None else {CAPTURE_HEADER: self.outcome}

    async def record(self, response_json: Any, status_code: int) -> None:
        if self._copy is None:
            return
        try:
            if status_code == 200 and not isinstance(response_json, dict):
                raise TypeError("a success body must be a JSON object")
            await self._store.capture(
                self._copy,
                "chat",
                self._request,
                response_json,
                status_code,
                attempt=self._attempt,
                case_key=self._case_key,
                occurrence=self._occurrence,
                files=self._files,
            )
        except FrozenCopySealed:
            self.outcome = "refused"
        except Exception as exc:
            self.outcome = "failed"
            log_capture_failure(
                "chat",
                exc,
                copy_id=self._copy.id,
                request=self._request,
                attempt=self._attempt,
            )
        else:
            self.outcome = "stored"

    async def finish(self, response: Response, body: Any) -> Any:
        """Capture the body the caller is about to receive, stamp the header, return the body."""
        await self.record(body, 200)
        response.headers.update(self.headers)
        return body

    async def record_exception(self, request: Request, exc: Exception) -> None:
        """Capture the error that ends the call, and stamp its response with the outcome.

        The exception is never changed except for the header: an ``HTTPException`` carries it,
        and any other exception is rendered by an app-level handler that reads what is published
        on ``request.state``.

        INVARIANT (OME-1970, review of #2069): `blob_unknown` is neither captured nor stamped.
        It says the gateway lacked a file, not what the model answered, and the Engine repeats
        that very call; a ``failed`` header would read as a capture-store outage.
        """
        if isinstance(exc, BlobUnknown):
            return
        status_code, detail = _error_view(exc)
        stored: dict[str, Any] = {"detail": detail}
        # WHY: a replayed 429 or 503 tells the client when to retry, as the live answer did. The
        # header name is read in any casing, as the client would see it.
        retry_after = (
            case_insensitive_header(exc.headers, RETRY_AFTER_HEADER)
            if isinstance(exc, HTTPException)
            else None
        )
        if retry_after is not None:
            stored[STORED_HEADERS_FIELD] = {RETRY_AFTER_HEADER: retry_after}
        # WHY: no client received a 499, so it is never an answer a replay may serve; the outcome
        # stays `failed` (nothing stored).
        if status_code != CLIENT_DISCONNECTED_STATUS:
            await self.record(stored, status_code)
        if not self.headers:
            return
        if isinstance(exc, HTTPException):
            exc.headers = {**(exc.headers or {}), **self.headers}
        else:
            publish_capture_headers(request, self.headers)


async def _begin_capture(
    request: Request,
    current_id: UUID,
    *,
    snapshot: dict[str, Any] | None,
    streaming: bool,
    attempt: int | None,
    files: RunFiles | None = None,
) -> _Capture:
    """Check the copy named by ``X-AIGW-Frozen-Copy``.

    Valid means: the copy exists, belongs to the caller, is ``open``, the call is not a stream
    (the gateway has no assembled body for a stream), and the two key headers are well formed
    (design §4.2). Anything else, an empty or malformed id included, is ``refused``.

    ``files`` (OME-1970): a request carrying Case files by blob reference is captured in key
    form, so its digest is the inline request's (decision 2) and its row holds the references.
    """
    if files is not None and snapshot is not None:
        snapshot = key_form(snapshot)
    raw = request.headers.get(COPY_HEADER)
    store = frozen_copy_store_for(request.app)
    if raw is None or snapshot is None:
        return _Capture(store, {}, None, None)
    if streaming:
        return _Capture(store, snapshot, None, "refused")
    # Q27: a bad or missing call key is refused, never read as absent: the call is served, and
    # nothing is stored.
    try:
        case_key, occurrence = parse_call_key(request.headers)
    except MalformedCallKey:
        return _Capture(store, snapshot, None, "refused")
    try:
        copy_row = await store.get(UUID(raw))
    except ValueError:
        return _Capture(store, snapshot, None, "refused")
    except Exception as exc:
        log_capture_failure("chat", exc)
        return _Capture(store, snapshot, None, "failed")
    if copy_row is None or copy_row.account_id != current_id or copy_row.status != STATUS_OPEN:
        return _Capture(store, snapshot, None, "refused")
    # ``failed`` until an insert succeeds: a call that ends without recording stored nothing.
    return _Capture(
        store,
        snapshot,
        copy_row,
        "failed",
        attempt=attempt,
        case_key=case_key,
        occurrence=occurrence,
        files=None if files is None else files.lookup,
    )


async def _look_up_cache(
    request: Request,
    *,
    body: dict[str, Any],
    plugin: ProviderPluginBase[Any],
    controls: GlobalCacheControls,
    files: RunFiles | None,
    provider: str,
) -> GlobalCacheOutcome:
    """The global cache stage; a reference request is keyed as its inline twin (OME-1970).

    With ``files``, the key form is hashed with each file read from the store (decision 2). A
    file the store dropped since the scope check is `BlobUnknown`, never a bypass.
    """
    if files is None:
        return await look_up_global_cache(request, body=body, plugin=plugin, controls=controls)
    try:
        return await look_up_global_cache(
            request, body=key_form(body), plugin=plugin, controls=controls, files=files.lookup
        )
    except UnknownBlobReference as unknown:
        raise logged_blob_unknown(unknown.sha256, stage="cache", provider=provider) from None


class _SentFileLeases:
    """One chat request's Case files, held so their leases end when the route function does."""

    def __init__(self) -> None:
        """No files yet: `_admit_media` sets them once the request's references are checked."""
        self.files: RunFiles | None = None


async def _sent_file_leases() -> AsyncIterator[_SentFileLeases]:
    """Run around `chat_completions`: when it ends, however it ends, let go of its sent files.

    INVARIANT (OME-1970 PR 6, review of #2215): the leases end after the LAST reader of a sent
    file, not when the dispatch ends. After the provider answered, the route still writes the
    cache entry and the frozen copy, and both read each file's URI through `RunFiles.lookup`.
    Ending the leases with the dispatch gave a dropped file's memory charge back while its text
    was still alive. Example: a file the store drops mid-call stays charged through the capture,
    and its charge and its text go together here.

    WHY a dependency and not a ``finally`` in the route: this also runs when the route is
    cancelled, and FastAPI ends a ``function``-scoped dependency as soon as the route function
    returns, before the response is sent.
    """
    held = _SentFileLeases()
    try:
        yield held
    finally:
        if held.files is not None:
            held.files.release_leases()


SentFileLeases = Annotated[_SentFileLeases, Depends(_sent_file_leases, scope="function")]


def _admit_media(
    request: Request,
    body: dict[str, Any],
    *,
    plugin: ProviderPluginBase[Any],
    provider: str,
    streaming: bool,
    caller: object,
    request_bytes: int,
    leases: _SentFileLeases,
) -> tuple[dict[str, Any], RunFiles | None]:
    """The data:-only media guard, accounted like the other ingress refusals (OME-1542).

    FEATURE (OME-1970): then the reference stage. INVARIANT (decision 3): its scope check runs
    here, before the frozen-copy check and the cache lookup, so a call whose files are not this
    run's (another run's token, none, never uploaded) is `blob_unknown` even when a cached answer
    for the same bytes exists. ``None`` for a request with no reference part. ``request_bytes``
    (the body as it arrived) and the inline body cap bound its resolved size (review of #2069),
    and so does the whole byte budget (PR 6): a call that could never fit it is refused here.
    ``leases`` is handed the files, so their leases end with the route (`_sent_file_leases`).
    """
    try:
        refuse_remote_media(
            body.get("messages") or [],
            provider=provider,
            allow_remote_image_urls=plugin.forwards_remote_image_urls,
        )
        # The provider's own slot rules (Anthropic's top-level `system`), at the same boundary.
        plugin.refuse_inadmissible_media(body)
        # OME-1807: the modality backstop — a part the routed model is PUBLISHED not to take is
        # refused here, before a paid upstream call. Unknown passes (owner decision A).
        check_input_modalities(
            body.get("messages") or [],
            provider=provider,
            modalities=routed_model_modality_evidence(
                plugin,
                str(body.get("model", "")),
                catalog=getattr(request.app.state, "model_catalog", None),
                admitted=getattr(request.app.state, "admitted_models", {}),
            ),
        )
        files: RunFiles | None = checked_run_files(
            body.get("messages") or [],
            store=request.app.state.media_store,
            caller=caller,
            token=request.headers.get(RUN_TOKEN_HEADER),
            provider=provider,
            streaming=streaming,
            request_bytes=request_bytes,
            max_bytes=request.app.state.settings.blob_resolved_request_max_bytes,
            stage="admit",
        )
        if files is not None:
            refuse_over_dispatch_budget(files, request.app.state.blob_dispatch_budget)
    except HTTPException:
        if not streaming:
            begin_accounting(request, plugin=plugin, provider=provider, model=body.get("model", ""))
        raise
    leases.files = files
    return body, files


@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request, response: Response, current: CurrentAccount, leases: SentFileLeases
) -> Any:
    # INVARIANT: authentication has already succeeded before this route-level boundary parses every
    # repeated header value; refusal therefore precedes body, cache, credential and dispatch work.
    with refusals_as_http():
        selector = selector_from_request(request)

    try:
        body = await request.json()
    except ValueError:
        # Malformed JSON is untrusted input, not a server fault (OME-428 D6).
        begin_accounting(request, plugin=None, provider="unresolved", model="")
        raise HTTPException(status_code=400, detail="request body must be valid JSON") from None
    streaming = isinstance(body, dict) and body.get("stream") is True
    shape_error = chat_body_shape_error(body)
    if shape_error is not None:
        if not streaming:
            begin_accounting(request, plugin=None, provider="unresolved", model="")
        raise HTTPException(status_code=400, detail=shape_error)

    # Popped immediately so the control object can never reach providers.
    # ``{"cache": {"use-cache": false}}`` opts out; absent, empty and an explicit
    # opt-in all participate. `ttl`, `s-maxage`, `no-cache` and `no-store` bypass as
    # `unsupported_control` rather than being silently honoured.
    try:
        body, cache_controls = prepare_ingress_body(body)
    except HTTPException:
        if not streaming:
            begin_accounting(request, plugin=None, provider="unresolved", model="")
        raise
    # FEATURE: OME-1307 — the request a frozen copy digests is the body AS IT IS HERE. Later stages
    # may rewrite or add to it (provider controls, projection, credentials), so a copy of it is
    # held, and only for a caller that named a copy.
    capture_snapshot = copy.deepcopy(body) if request.headers.get(COPY_HEADER) is not None else None

    model = body.get("model", "")
    provider = model.split("/", 1)[0] if "/" in model else None
    if not provider:
        if not streaming:
            begin_accounting(
                request,
                plugin=None,
                provider="unresolved",
                model=model,
            )
        raise HTTPException(status_code=400, detail="model must be provider-prefixed")

    registry: ProviderRegistry = request.app.state.providers
    plugin = registry.get(provider)
    if plugin is None:
        if not streaming:
            begin_accounting(
                request,
                plugin=None,
                provider="unresolved",
                model=model,
            )
        raise HTTPException(status_code=400, detail=f"unknown provider: {provider}")

    # OME-479 §4.5 tier (a): neutralize this provider's own LiteLLM control-plane
    # fields (caching/guardrails/prompt-management/named-credential selectors)
    # BEFORE classification, so they are authorized structurally instead of being
    # rejected as unknown model params. Pairs with the provider-neutral
    # strip_dispatch_controls already applied at ingress; the default is identity.
    #
    # OME-305: MOVED ahead of the pre-cache stage. These fields are provider control
    # plane, not part of the caller's model call, and the global key adjudicates every
    # surviving field — so left in place they would make every request of an affected
    # provider bypass on an unknown field. OpenRouter alone carries eleven of them,
    # including ``litellm_credential_name``, a CREDENTIAL SELECTOR: keyed it would be
    # a plan §10 stop condition, and ignored it would be a wrong-hit collision class.
    # Stripping first is what makes it neither.
    #
    # FEATURE (OME-1542): then image and file parts are admitted only as `data:` URIs, so our
    # process never fetches a caller's URL (LiteLLM would, for Anthropic, Ollama and the OpenAI
    # wire). INVARIANT: BEFORE the cache stage, credential resolution and dispatch — a refused
    # request can neither hit nor fill the cache, and nothing is sent upstream.
    # OME-1970: and Case files by blob reference are scope-checked (``files``, else ``None``).
    body, files = _admit_media(
        request,
        plugin.strip_provider_dispatch_controls(body),
        plugin=plugin,
        provider=provider,
        streaming=streaming,
        caller=current.id,
        request_bytes=len(await request.body()),
        leases=leases,
    )

    # OME-303: non-streaming accounting is gateway-owned and default-on. Streaming
    # bypasses it until SSE usage can be observed without consuming or delaying the stream.
    # This branch runs BEFORE the cache stage, so a non-streaming HIT still gets metadata.
    accounting = (
        None
        if streaming
        else begin_accounting(request, plugin=plugin, provider=provider, model=model)
    )

    # ==================================================================
    # STAGE 1 — the global cache, BEFORE any CREDENTIAL is resolved.
    # ==================================================================
    # INVARIANT (the ticket's central inversion): no auth mode, no provider credential
    # and no OAuth connection has been resolved at this point, and a hit returns
    # without resolving any of them. That is what lets one stored response serve every
    # caller who sends the identical request — including one whose provider is not
    # connected, or whose Connection is pending or errored.
    #
    # OME-1323 (D2) retired the OME-305 §57 pre-cache read of stored Profile defaults: the
    # key covers the caller's hardened body and nothing else, so no Connection, pair marker
    # or credential is read here and a hit decrypts nothing at all.
    # WHY: an unreadable Connection or marker store therefore never forces a cache bypass.
    # It can still fail credential resolution on a miss (Stage 2).
    # INVARIANT: this ONE body feeds both the key and the dispatch, so the two cannot
    # describe different requests.
    account_id = str(current.id)
    access = provider_access_for(request.app)
    # FEATURE: OME-1307 — the frozen-copy check, BEFORE the cache stage so a hit is captured too.
    # Refusals above (bad JSON, bad shape, unknown provider) are not captured; everything that
    # raises below is. A caller that sent no header gets an inert `capture`.
    capture = await _begin_capture(
        request,
        current.id,
        snapshot=capture_snapshot,
        streaming=streaming,
        attempt=cache_controls.attempt,
        files=files,
    )
    try:
        # AIDEV-NOTE: do not wrap this in ``in_transaction()``. On Postgres, a failed
        # cache SELECT or hit-metadata UPDATE aborts the outer transaction even though
        # this stage converts the failure to a bypass, poisoning later route statements.
        cache_outcome = await _look_up_cache(
            request,
            body=body,
            plugin=plugin,
            controls=cache_controls,
            files=files,
            provider=provider,
        )
        if accounting is not None:
            accounting.cache_status = cache_outcome.status
        if cache_outcome.is_hit and cache_outcome.response is not None:
            # ACCEPTED CONSEQUENCE (decision 2): a hit skips the auth-mode-specific
            # parameter validation a miss would run. Deliberate and approved — the
            # auth-INDEPENDENT half (schema validity, unknown fields, mode-restricted
            # paths) is enforced inside the key builder, so what a hit skips is only the
            # per-mode validation, and the response being served was produced by a real
            # dispatch of this exact call. Do not add a credential read here to "check"
            # it: that would defeat the entire purpose of the inversion.
            # "This exact call" is the caller's own body (OME-1323, D2): no stored Profile
            # default is merged, so the key describes everything the provider is asked.
            set_global_cache_headers(response, cache_outcome)
            # OME-303: a hit dispatched nothing, so `attempts` is empty and
            # `observed_new_attempts` is 0. Limited cached-final-response evidence is
            # explicitly not current spend. Metadata goes on a COPY:
            # `cache_outcome.response` is the store's replayed row.
            cached_response = request.app.state.taxonomy_plugin.sanitize_provider_response(
                cache_outcome.response
            )
            # C4/ERD §5.5: the stored block travels with the hit. ``attach_hit_metadata``
            # prefers it and falls back to the provider's own mapper when it is absent.
            hit_body = attach_hit_metadata(
                cached_response,
                accounting,
                plugin=plugin,
                entry_metadata=cache_outcome.metadata,
            )
            return await capture.finish(response, hit_body)

        # ==================================================================
        # STAGE 2 — a miss or a bypass: resolve identity and dispatch.
        # ==================================================================
        # AIDEV-NOTE: this stays HERE, after the cache stage. It raises 404/409/401, so
        # hoisting it would let those preempt a cache hit. The target's historical
        # ``defaults`` are NOT merged (OME-1323, D2): the dispatch must be the request the
        # key describes.
        target, auth_mode = await _resolve_credential_target(
            access,
            app=request.app,
            account_id=account_id,
            provider=provider,
            selector=selector,
            plugin=plugin,
        )

        # OME-479 §4.5: classify every optional parameter against the provider's enabled
        # rule set for the REAL (never caller-declared) auth mode, and project accepted
        # fields into a fresh normalized body. This runs before provider normalization,
        # cache planning, and (crucially) credential injection — so unknown, disabled,
        # wrong-auth, malformed and duplicate-channel parameters fail closed with
        # HTTP-safe paths before any credential is read or any provider is dispatched.
        rules = tuple(plugin.chat_parameter_rules(model=model, auth_type=auth_mode))
        try:
            body = classify_and_project_chat_parameters(
                body,
                rules=rules,
                auth_mode=auth_mode,
            )
        except UnsupportedParametersError as exc:
            # Every classified path is the caller's own (OME-1323, D2), so the rejection is
            # reported whole. Reason codes only — the classifier never carries raw values.
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "unsupported_parameters",
                    "provider": provider,
                    "rejected": exc.rejected,
                    "message": (
                        "one or more parameters are not enabled for this model; "
                        "see the model parameter contract"
                    ),
                },
            ) from None

        # OME-640: a per-path rule cannot say "these two accepted fields cannot travel
        # together on THIS model under THIS auth mode", so the provider gets one seam
        # to say it — on the projected body, still ahead of provider preparation,
        # cache planning, credential access and dispatch. The default accepts
        # everything, so a provider that states no cross-field constraint is unaffected.
        try:
            plugin.validate_chat_parameter_combination(body, model=model, auth_mode=auth_mode)
        except IncompatibleParametersError as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "incompatible_parameters",
                    "provider": provider,
                    "conflict": list(exc.paths),
                    "message": exc.reason,
                },
            ) from None

        # INVARIANT: provider
        # reconstruction failures precede ALL cache planning. Stage 1 runs BEFORE
        # `prepare_chat_body`, so that ordering is now upheld inside the projection
        # instead: OpenRouter's `global_cache_projection` calls the same
        # `build_provider_policy` reconstruction and returns `CacheBypass` when it raises,
        # so a body whose routing policy cannot be rebuilt performs no read and no write
        # and reaches its existing 503 rather than being answered 200 from cache.
        body = plugin.prepare_chat_body(body)

        if streaming and not plugin.supports_chat_streaming():
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "streaming_not_supported",
                    "provider": provider,
                    "message": f"{provider} does not support streaming through this gateway yet",
                },
            )

        observation: DispatchObservation | None = None
        if not streaming and _supports_operational_outcome_classification(plugin):
            operational_access = operational_access_for(request.app)
            if operational_access is not None:
                with refusals_as_http():
                    observation = await operational_access.begin_dispatch(
                        target, plugin=plugin, provider=provider
                    )

        await _authorize_and_seal(access, target, plugin=plugin, provider=provider, body=body)

        # NOTE: overload retry covers the non-streaming path only; streaming responses
        # commit a 200 status before dispatch, so a mid-stream 429/503 cannot be retried.
        if streaming:
            # INVARIANT: reaching here means ``stream`` is truthy, and a truthy ``stream``
            # is a structural bypass in the eligibility layer — so the outcome is always a
            # bypass and no write can follow. The headers therefore come from the SAME
            # outcome the non-streaming path publishes rather than being hand-spelled;
            # The old dispatch-side cache hardcoded ``bypass`` here with an ``or "stream"``
            # fallback, not distinguish "streaming" from "the operator disabled the cache".
            return StreamingResponse(
                _stream(plugin, body, provider=provider),
                media_type="text/event-stream",
                headers={**global_cache_headers(cache_outcome), **capture.headers},
            )

        # OME-303: inject the gateway's observed LiteLLM client for an accounted request
        # whose provider declared `litellm_async_http`; then normalize each observed
        # send's OWN raw provider evidence before success OR error metadata can render.
        result = await _dispatch_and_finalize_accounting(
            request,
            plugin=plugin,
            provider=provider,
            body=body,
            accounting=accounting,
            account_id=account_id,
            target=target,
            observation=observation,
            files=files,
        )
        result = request.app.state.taxonomy_plugin.sanitize_provider_response(result)

        # STAGE 3 — fill the global entry this request missed on.
        # INVARIANT: only a MISS on an eligible request writes (``should_store``). A
        # bypass never writes, and neither does a read that failed — see
        # ``GlobalCacheOutcome.should_store``.
        # INVARIANT: the write cannot fail this request. ``store_global_response`` never
        # raises, and a lost race leaves the FIRST stored response in place, so the value
        # returned to this caller is always the one their own dispatch produced.
        write_status = None
        if cache_outcome.should_store:
            write_status = await store_global_response(
                request,
                outcome=cache_outcome,
                result=result,
                dispatch_body=body,
                accounting=accounting,
            )
        set_global_cache_headers(response, cache_outcome, write_status=write_status)
        # OME-303 INVARIANT (§6): metadata is attached to a COPY, and STRICTLY AFTER the
        # store above. The cache row must stay provider-compatible for every future replay,
        # and `store_global_response` measures `response_size_bytes` against what it is
        # handed — attaching first could push an otherwise cacheable response over the cap.
        if not isinstance(result, dict):
            return await capture.finish(response, result)
        return await capture.finish(
            response, attach_success_metadata(result, accounting, cache_status=cache_outcome.status)
        )
    except Exception as exc:
        await capture.record_exception(request, exc)
        raise

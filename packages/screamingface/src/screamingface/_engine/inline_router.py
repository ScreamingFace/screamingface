"""The inline sf.Router call: local checks, one capability, one root GET and its answer (C13).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher, ``client.route_answer(
router, question)`` answers my question with a Router I defined in code, and tells me how it was
routed, without registering a Run.

FEATURE (C13): ``capture=True`` seals a frozen copy of the call and reports it; ``pinned_cache=``
replays a sealed copy with no new provider call. The default call is unchanged.

Order, each step refusing before the next request:
1. an exactly empty question; the URL4 expression: select-all, the definition, the question's
   text (local);
2. the final encoded root target against the Engine's 16 KiB limit (C16, local);
3. the Engine's capabilities (C12, ``GET /v1/capabilities``), with ``classify-frozen-copy-v1``
   for capture and replay;
4. a scoring classifier's catalogue row (C17, ``GET /v1/classifiers``), except for a replay;
5. one capability (``POST /token``);
6. for capture and replay, the same capability's events, attached and drained from here on;
7. one root ``GET /?q=``: its ``200`` body, or the run's outcome from the same capability's events.

INVARIANT: one execution GET per call, never sent again and never replaced by a POST.
INVARIANT: ``run_id`` is None in the answer and in both Router errors: the call registers no Run.
INVARIANT (capture): missing or malformed metadata never replaces the outcome; it clears the
capture fields and warns once.
INVARIANT (replay): an answer is returned only when the Engine attested the requested copy.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from screamingface._engine.capture_stream import Collector
from screamingface._engine.root_get import Pending, root_path, send
from screamingface._engine.router_answer import DecodedRouterAnswer, decode_router_answer
from screamingface._engine.topic_events import Opener, events_url, recover, redeemer, socket
from screamingface._engine.transport import _mint_sync, _websocket_ssl_context
from screamingface._evaluation.capability_requirements import capabilities_for
from screamingface._evaluation.capture_metadata import captured, replayed
from screamingface._evaluation.inline_router_checks import (
    check_classifier,
    check_question,
    inline_expression,
)
from screamingface._evaluation.router_projection import router_answer
from screamingface.errors import ExecutionError, RouterResultError

if TYPE_CHECKING:
    import httpx

    from screamingface._engine.classifiers import ClassifierInfo
    from screamingface._engine.direct_get import EngineGet
    from screamingface._surface.prepared import PreparedRouterQuestion
    from screamingface._surface.router import Router
    from screamingface.routing import RouterAnswer


@dataclass(frozen=True)
class InlineEngine:
    """What the inline call uses of the Client: its never-replayed GET, its HTTP session (mint
    and artifact reads), its C12 check, its classifier catalogue and its socket headers."""

    get: EngineGet
    http: httpx.Client
    require: Callable[[frozenset[str]], None]
    classifiers: Callable[[], Sequence[ClassifierInfo]]
    socket_headers: Callable[[], Mapping[str, str]]
    engine_url: str


def route_inline(
    engine: InlineEngine,
    router: Router,
    question: str | PreparedRouterQuestion,
    *,
    capture: bool = False,
    pinned_cache: str | None = None,
) -> RouterAnswer:
    """``router``'s answer to ``question``, from one root GET on the Engine; the modes are
    already checked (``check_modes``)."""

    if isinstance(question, str):
        check_question(question)
    path = root_path(engine.engine_url, inline_expression(router, question))
    recorded = capture or pinned_cache is not None
    # WHY: a stored definition or question is read by reference only on an Engine that has both.
    by_reference = router._prepared is not None or not isinstance(question, str)
    engine.require(
        capabilities_for(
            ("router",),
            frozen_copy=recorded,
            prepared=by_reference,
            # WHY (C19): a `select="all"` block carries a mark that `router-placement-v1` covers.
            placed=router.select == "all",
        )
    )
    if pinned_cache is None:
        # WHY not for a replay: it reads the classifier's sealed answer, never the classifier,
        # and the Engine checks the copy against the Router itself.
        check_classifier(router, question, engine.classifiers)
    token = _mint_sync(engine.http)
    if recorded:
        return _recorded(engine, path, token, capture, pinned_cache, prepared=by_reference)
    sent = send(engine.get, engine.engine_url, path, token, prepared=by_reference)
    body = sent if isinstance(sent, bytes) else _recovered(engine, token, sent, by_reference)
    return router_answer(_decoded(body), None)


def _recorded(
    engine: InlineEngine,
    path: str,
    token: str,
    capture: bool,
    pinned_cache: str | None,
    *,
    prepared: bool,
) -> RouterAnswer:
    """A capture or replay call: its events attached first, then its one GET."""

    opener = _opener(engine, token)
    events = Collector(opener)
    events.attach()
    try:
        sent = send(
            engine.get,
            engine.engine_url,
            path,
            token,
            capture=capture,
            pinned_cache=pinned_cache,
            prepared=prepared,
        )
        if isinstance(sent, bytes):
            # INVARIANT: the metadata budget starts when the body has been read.
            summary = events.summary(events.deadline())
            body = sent
        else:
            # WHY close first: recovery continues from what the reader saw, with one reader.
            events.close()
            body = recover(
                opener,
                redeemer(engine.http, token),
                accepted=sent.accepted,
                progress=events.progress,
                prepared=prepared,
            )
            summary = events.progress.capture
    finally:
        events.close()
    decoded = _decoded(body)
    if pinned_cache is not None:
        return router_answer(decoded, None, replayed(summary, pinned_cache))
    return router_answer(decoded, None, captured(summary))


def _decoded(body: bytes) -> DecodedRouterAnswer:
    try:
        return decode_router_answer(body)
    except ExecutionError as exc:
        raise _result_error(exc) from exc


def _opener(engine: InlineEngine, token: str) -> Opener:
    return socket(
        events_url(engine.engine_url, token),
        engine.socket_headers,
        _websocket_ssl_context(engine.engine_url),
    )


def _recovered(engine: InlineEngine, token: str, pending: Pending, prepared: bool) -> bytes:
    """The run's result body from the same capability's events: the GET is not sent again.

    ``prepared``: the call reads a prepared input, so its events end with the Engine's decision.
    """

    return recover(
        _opener(engine, token),
        redeemer(engine.http, token),
        accepted=pending.accepted,
        prepared=prepared,
    )


def _result_error(exc: ExecutionError) -> RouterResultError:
    return RouterResultError(
        "The sf.Router call finished, but its answer could not be read; asking again would run "
        f"it again. {exc.message}",
        code=exc.code,
        run_id=None,
        status=exc.status,
        details=exc.details,
        hint=exc.hint,
        trace_id=exc.trace_id,
    )


__all__ = ["InlineEngine", "route_inline"]

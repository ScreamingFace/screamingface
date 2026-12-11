"""The test call of one source alone: ``sf.DataSource(...).fetch()``.

FEATURE: SyftHub route, plan PD44, spec D16.7 (docs/spec/2026-12-03-syfthub-search-route.md). This
call is for tests only (owner decision A21): a user checks a source id, a query and a token before
a paid run. It is a sync call, it sends one search request (after the capability read and the run
token), and it does not try again or wait for a later answer.

Order, each step refusing before the next request:
1. a query that is ``sf.REQUEST`` or a ``sf.Model`` (local): this call has no request;
2. the default client and its SyftHub connection (local): no connection raises;
3. the expression: the call of the source that the compile writes (PD34), and its encoded size;
4. the Engine's capabilities (``GET /v1/capabilities``), with ``syfthub-source-v1``;
5. one run capability (``POST /token``);
6. one root ``GET /?q=`` with the capability and the token header: a ``200`` body is the text.

INVARIANT: one execution GET for each call, never sent again. An answer that is not final raises.
INVARIANT: no text of this module holds a part of the token; the token is only in its header.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from url4 import Source, render

from screamingface._engine.root_get import Pending, root_path, send
from screamingface._engine.transport import _mint_sync
from screamingface._evaluation.candidate import _url4_text, source_call
from screamingface._evaluation.capability_requirements import SYFTHUB_SOURCE
from screamingface._evaluation.source_run import SOURCE_TOKEN_NEEDED
from screamingface._inference.source_auth import SOURCE_AUTH_HEADER
from screamingface.errors import ExecutionError
from screamingface.source import REQUEST

if TYPE_CHECKING:
    import httpx

    from screamingface._engine.direct_get import EngineGet
    from screamingface.source import DataSource

LABEL = "sf.DataSource"


@dataclass(frozen=True)
class SourceEngine:
    """What ``fetch()`` uses of the Client: its never-replayed GET, its HTTP session (the mint),
    its C12 check, its Engine URL and the URL4-Auth-Token value of its SyftHub connection (None
    with no connection)."""

    get: EngineGet
    http: httpx.Client
    require: Callable[[frozenset[str]], None]
    engine_url: str
    # INVARIANT: the value holds the caller's SyftHub token, so it stays out of the repr.
    source_auth: str | None = field(default=None, repr=False)


def fetch(source: DataSource) -> str:
    """The documents of ``source`` as text, from one root GET on the default client's Engine,
    with the SyftHub connection of that client.

    Raises:
        ValueError: the query is ``sf.REQUEST`` or a ``sf.Model``, or the default client has
            no SyftHub connection.
        ExecutionError: the route refused the call (its code), or no final answer came
            (``source_outcome_unknown``).
    """

    if not isinstance(source.query, str):
        raise ValueError(
            "fetch() needs a text query: sf.REQUEST has no request outside a recipe"
            if source.query is REQUEST
            else "fetch() needs a text query: a query model runs only inside a recipe"
        )
    # WHY lazy: the default client module imports the whole client; a top-level import here would
    # make an import cycle and load the client for each import of this module.
    from screamingface import _default_client

    engine = _default_client.default_client()._source_engine()
    if engine.source_auth is None:
        raise ValueError(SOURCE_TOKEN_NEEDED)
    # WHY ``.value``: the named call does not render as a root expression; its value is the same
    # node that the compile writes (PD34), so the Engine gets the same call. ``source_call``
    # always gives a named ``Source``; its type is the wider ``Node`` of ``url4.src``.
    call = cast(
        Source, source_call(source, binding="source_1", query_text=_url4_text(source.query))
    )
    expression = render(call.value)
    path = root_path(engine.engine_url, expression, label=LABEL)
    engine.require(frozenset({SYFTHUB_SOURCE}))
    token = _mint_sync(engine.http)
    sent = send(
        engine.get,
        engine.engine_url,
        path,
        token,
        extra_headers={SOURCE_AUTH_HEADER: engine.source_auth},
        label=LABEL,
    )
    if isinstance(sent, Pending):
        raise ExecutionError(
            "The sf.DataSource call gave no final answer. The SF Engine can still run it; fetch() "
            "does not wait and does not ask again",
            code="source_outcome_unknown",
            permanent=False,
        )
    # WHY replace: the route gives UTF-8 text, and one bad byte must not hide the documents.
    return sent.decode("utf-8", errors="replace")


__all__ = ["SourceEngine", "fetch"]

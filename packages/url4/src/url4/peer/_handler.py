"""The call of a registered handler of a :class:`~url4.peer.server.Url4Node`.

Split from peer/_dispatch.py (the module-size cap): the dispatch module owns the order in which
a target crosses the registries of a node, and this module owns the call itself. The wire path
(:func:`url4.peer._dispatch.call_endpoint`) and the in-process path
(:mod:`url4.peer._inprocess`) call an endpoint through :func:`call_handler`, so the two
paths cannot differ in what a handler call does.
"""

from __future__ import annotations

from collections.abc import Awaitable
from inspect import isawaitable
from typing import TYPE_CHECKING

from url4.dag.upstream import calling

if TYPE_CHECKING:  # types only: this module builds no request and no node
    from url4.peer._dispatch import Request
    from url4.peer.server import Url4Node


async def call_handler(node: Url4Node, request: Request) -> str:
    """Call the endpoint handler of ``request.path`` and give its text.

    INVARIANT (`url4.dag.upstream`): the label of the calling step gets the path before the
    handler runs, so the handler and each later call under the same step can read it.
    """
    with calling(request.path):
        return await _text(node._endpoints[request.path](request))


async def _text(result: str | Awaitable[str]) -> str:
    """The text of a handler result: a handler gives text or an awaitable of text."""
    return await result if isawaitable(result) else result

"""The accounting collector lets go of a provider request once its send is resolved.

FEATURE: per-observed-attempt usage accounting (OME-303), and the gateway's memory under large
requests (OME-1970). The collector correlates httpx hooks by ``id(request)`` and holds the
request while its send is open, so that id cannot be reused by a later object.

INVARIANT under test: that hold ends when the send is resolved. The request carries its whole
body (up to 30,000,000 bytes on the blob-reference path), and the collector outlives the call:
the pooled provider connection, LiteLLM's logging worker and the inbound keep-alive connection
each keep the context it is bound in. Measured 2 Dec 2026 in the gateway's image: two finished
29 MB request bodies were still alive beside the call in flight, held only by this reference.
"""

from __future__ import annotations

import gc
import weakref

from aigateway.plugins.taxonomy import TRANSPORT_LITELLM_ASYNC_HTTP
from aigateway.plugins.taxonomy.collector import RequestAccountingCollector

_URL: str = "https://openrouter.ai/api/v1/chat/completions"


class _Request:
    """Stand-in for the httpx Request the hooks correlate on: an object with a URL and a body.

    A real class (not ``object()``) so a test can hold a weak reference to it, which is how each
    test below asks "does anything still refer to this request?".
    """

    def __init__(self, url: str = _URL) -> None:
        self.url: str = url
        self.body: bytes = bytes(4096)


def _collector() -> RequestAccountingCollector:
    """A collector with one dispatch open, as the chat route hands it to the hooks."""
    collector = RequestAccountingCollector(
        provider="openrouter",
        requested_model="openrouter/some-model",
        transport=TRANSPORT_LITELLM_ASYNC_HTTP,
    )
    collector.begin_dispatch()
    return collector


def _alive(request: weakref.ref[_Request]) -> bool:
    """Whether anything still refers to the request, after a full collection."""
    gc.collect()
    return request() is not None


def test_a_completed_send_no_longer_holds_its_request() -> None:
    collector = _collector()
    request = _Request()
    watched: weakref.ref[_Request] = weakref.ref(request)
    collector.on_send_admitted(request)

    collector.on_response_completed(request, status=200, raw_evidence={})
    del request

    assert not _alive(watched), "the collector still holds a finished call's request"
    # The record of the send is untouched: only the request is let go.
    assert [record.outcome for record in collector.records()] == ["succeeded"]
    assert collector.status() == "complete"


def test_a_send_finalized_as_failed_no_longer_holds_its_request() -> None:
    # WHY: a dispatch that escapes with no response hook (a timeout, a dropped connection) is
    # resolved by the chat route, not by a response. Its request body is just as large.
    collector = _collector()
    request = _Request()
    watched: weakref.ref[_Request] = weakref.ref(request)
    collector.on_send_admitted(request)

    assert collector.finalize_last_open_failure(
        outcome="transport_error", failure_code="transport_error"
    )
    del request

    assert not _alive(watched)
    assert [record.outcome for record in collector.records()] == ["transport_error"]


def test_a_send_closed_by_the_next_admission_no_longer_holds_its_request() -> None:
    # WHY: LiteLLM's hidden resend admits a second request while the first never got a response;
    # the collector closes the first as a transport error. Both bodies are full size.
    collector = _collector()
    first = _Request()
    second = _Request()
    first_watched: weakref.ref[_Request] = weakref.ref(first)
    second_watched: weakref.ref[_Request] = weakref.ref(second)
    collector.on_send_admitted(first)

    collector.on_send_admitted(second)
    del first, second

    assert not _alive(first_watched)
    # The second send is still open, so its key must stay unique: it is held.
    assert _alive(second_watched)
    assert [record.outcome for record in collector.records()] == [
        "transport_error",
        "indeterminate",
    ]


def test_an_open_send_keeps_its_request_so_its_key_cannot_be_reused() -> None:
    # INVARIANT kept from before: while a send is open its request is held, because a freed
    # request's id() can be handed to a new object, and a callback for that object would then
    # resolve the wrong send.
    collector = _collector()
    request = _Request()
    watched: weakref.ref[_Request] = weakref.ref(request)

    collector.on_send_admitted(request)
    del request

    assert _alive(watched)


def test_a_send_waiting_for_its_redirect_hop_keeps_its_request() -> None:
    collector = _collector()
    request = _Request()
    watched: weakref.ref[_Request] = weakref.ref(request)
    collector.on_send_admitted(request)

    collector.on_redirect_observed(request, target="https://openrouter.ai/api/v2/chat")
    del request

    assert _alive(watched)
    assert collector.status() == "partial"


def test_a_late_callback_for_a_resolved_send_changes_no_record() -> None:
    # WHY: letting the request go must not reopen the send. A second response callback for the
    # same request (or for a new object that was handed its id) is ignored, as before.
    collector = _collector()
    request = _Request()
    collector.on_send_admitted(request)
    collector.on_response_completed(request, status=200, raw_evidence={"id": "gen-1"})
    before = collector.records()

    collector.on_response_completed(request, status=500, raw_evidence={"id": "gen-2"})
    collector.on_redirect_observed(request, target="https://openrouter.ai/elsewhere")

    assert collector.records() == before
    assert [record.http_status for record in collector.records()] == [200]

"""One passing upload failure no longer fails every call waiting on that file (OME-1970 PR 8).

FEATURE: every call of a run that needs a Case file awaits ONE shared upload, so before this a
single 503 or dropped connection on that upload failed all 5 members of a Fusion at once, with
no retry, where an inline call would have been asked again. The upload now follows the chat
post's retry rule: a lost connection, a busy upload slot (503 ``blob_upload_busy``, after its
``Retry-After``) or a read timeout (408 ``blob_upload_timeout``) is sent again once, and a
Candidate's upload answered 429 or 5xx is asked again twice with the Candidate waits. 411, 413
``blob_too_large`` and 422 ``blob_digest_mismatch`` stay permanent.
STORY: as the operator of a 5-member Fusion, one bad second at the gateway's upload route costs
one more upload, not five Cases.
"""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from case_file_gateway_support import LosingGateway, call_model, endpoint, gateway_error

from screamingface_engine.candidate_scope import candidate_invocation_scope
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world import candidate_call_retry, gateway_transport
from screamingface_engine.world.case_file_refs import run_case_files
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record each retry's wait instead of sleeping it, with no jitter."""
    waits: list[float] = []

    async def record(_attempt: int, delay: float) -> None:
        waits.append(delay)

    monkeypatch.setattr(gateway_transport, "_wait_to_retry", record)
    monkeypatch.setattr(candidate_call_retry, "_jitter", lambda _low, _high: 0.0)
    return waits


async def test_one_passing_upload_failure_is_asked_again_for_every_member(
    _waits: list[float],
) -> None:
    # The review's repro: 503 once on the upload, then 201, with 5 members calling at once.
    gateway = LosingGateway(upload_steps=[gateway_error(503, "gateway_internal_error")])
    async with gateway.client() as client:
        handler = endpoint(client, blob_refs=True)
        with run_case_files(), candidate_invocation_scope():
            answers: list[str] = await asyncio.gather(*(call_model(handler) for _ in range(5)))

    assert answers == ["42"] * 5
    assert len(gateway.uploads) == 2
    assert len(gateway.calls) == 5
    # The Candidate schedule's first wait, as the chat call's own retry would wait.
    assert _waits == [candidate_call_retry.RETRY_WAITS_S[0]]


async def test_a_busy_upload_slot_is_sent_again_after_its_retry_after(
    _waits: list[float],
) -> None:
    # A judge's upload too: the quick re-send is the one every chat post gets on a busy queue.
    busy = gateway_error(503, "blob_upload_busy", {"Retry-After": "1"})
    gateway = LosingGateway(upload_steps=[busy])
    async with gateway.client() as client:
        with run_case_files():
            assert await call_model(endpoint(client, blob_refs=True)) == "42"

    assert len(gateway.uploads) == 2
    assert _waits == [1.0]


async def test_an_upload_read_timeout_is_sent_again() -> None:
    gateway = LosingGateway(upload_steps=[gateway_error(408, "blob_upload_timeout")])
    async with gateway.client() as client:
        with run_case_files():
            assert await call_model(endpoint(client, blob_refs=True)) == "42"

    assert len(gateway.uploads) == 2


async def test_an_upload_read_timeout_is_sent_again_only_once() -> None:
    timeout = gateway_error(408, "blob_upload_timeout")
    gateway = LosingGateway(upload_steps=[timeout, timeout])
    async with gateway.client() as client:
        with (
            run_case_files(),
            candidate_invocation_scope(),
            pytest.raises(ResolutionError) as failed,
        ):
            await call_model(endpoint(client, blob_refs=True))

    # INVARIANT: a 408 is not a Candidate's temporary answer, so stage 2 never adds to it.
    assert len(gateway.uploads) == 2
    assert gateway.calls == []
    # WHY retryable: a stalled body is a passing failure (spec 5.8, Permanent: no), so the
    # report says retryable and keeps the gateway's own code.
    assert failed.value.code == "blob_upload_timeout"
    assert failed.value.permanent is False


async def test_a_candidate_upload_failing_every_time_is_asked_again_twice_then_fails(
    _waits: list[float],
) -> None:
    # Example: the upload route answers 503 to all 3 tries a Candidate's chat call would get.
    failing = gateway_error(503, "gateway_internal_error")
    gateway = LosingGateway(upload_steps=[failing, failing, failing, failing])
    async with gateway.client() as client:
        with (
            run_case_files(),
            candidate_invocation_scope(),
            pytest.raises(ResolutionError) as failed,
        ):
            await call_model(endpoint(client, blob_refs=True))

    # INVARIANT: the Candidate's 2 retries with its 10 s and 30 s waits, then the answer stands.
    assert len(gateway.uploads) == 3
    assert _waits == list(candidate_call_retry.RETRY_WAITS_S)
    assert failed.value.permanent is False
    assert gateway.calls == []


async def test_a_judge_upload_answered_503_is_not_asked_again(_waits: list[float]) -> None:
    # WHY one PUT: a judge's call has its own re-asks, so the upload adds none to them.
    gateway = LosingGateway(upload_steps=[gateway_error(503, "gateway_internal_error")])
    async with gateway.client() as client:
        with run_case_files(), pytest.raises(ResolutionError):
            await call_model(endpoint(client, blob_refs=True))

    assert len(gateway.uploads) == 1
    assert _waits == []


async def test_an_upload_retry_that_would_outlast_the_deadline_is_not_started(
    _waits: list[float],
) -> None:
    # Example: 12 s left, but the 10 s wait plus one full upload (the client's 5 s read
    # timeout) needs 15 s, so the 201 that a second try would get is never asked for.
    gateway = LosingGateway(upload_steps=[gateway_error(503, "gateway_internal_error")])
    async with gateway.client() as client:
        with (
            request_scope(RequestScope(origin="run", deadline=time.monotonic() + 12.0)),
            run_case_files(),
            candidate_invocation_scope(),
            pytest.raises(ResolutionError),
        ):
            await call_model(endpoint(client, blob_refs=True))

    assert len(gateway.uploads) == 1
    assert _waits == []


async def test_a_lost_connection_on_the_upload_is_sent_again() -> None:
    gateway = LosingGateway(upload_steps=[httpx.ReadError("connection reset")])
    async with gateway.client() as client:
        with run_case_files():
            assert await call_model(endpoint(client, blob_refs=True)) == "42"

    assert len(gateway.uploads) == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [(411, "length_required"), (413, "blob_too_large"), (422, "blob_digest_mismatch")],
)
async def test_a_refused_upload_is_never_asked_again(status: int, code: str) -> None:
    # AIDEV-NOTE: a guard on the new retry, so green on PR 7 by construction (it never retried):
    # a refusal would be refused on every try, so asking again only spends time.
    gateway = LosingGateway(upload_steps=[gateway_error(status, code)])
    async with gateway.client() as client:
        with (
            run_case_files(),
            candidate_invocation_scope(),
            pytest.raises(ResolutionError) as refused,
        ):
            await call_model(endpoint(client, blob_refs=True))

    assert refused.value.permanent is True
    assert len(gateway.uploads) == 1
    assert gateway.calls == []


async def test_an_unsupported_file_type_is_never_asked_again_and_stays_inline() -> None:
    # AIDEV-NOTE: a guard on the new retry, green on PR 7 by construction: a 415 is "not stored"
    # (PR 7), so the part rides inline and the call is answered after one upload try.
    gateway = LosingGateway(upload_steps=[gateway_error(415, "blob_unsupported_media_type")])
    async with gateway.client() as client:
        with run_case_files(), candidate_invocation_scope():
            assert await call_model(endpoint(client, blob_refs=True)) == "42"

    assert len(gateway.uploads) == 1
    (sent,) = gateway.calls
    assert b"data:image/png;base64," in sent.content

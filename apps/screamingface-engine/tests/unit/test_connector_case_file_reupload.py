"""A call whose Case file the gateway lost uploads it again and repeats once (OME-1970 PR 8).

FEATURE: with ``blob_refs`` on, a call names its Case file by a blob reference and the gateway
swaps the stored file in. The gateway keeps files in one pod's memory, so a file can be dropped
for room or lost on a restart, and the call is answered 503 ``blob_unknown``. The Engine then
forgets that upload, uploads the file again (one upload shared by every call that met the same
loss) and repeats the call once with the same request; a second ``blob_unknown`` fails the call
as ``x.blob_unknown``.
STORY: as the operator of a 5-member Fusion on a picture Benchmark, a gateway restart mid-run
costs one upload, not the Case.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from typing import Any

import pytest
from case_file_gateway_support import (
    PICTURE_PART,
    PNG_BYTES,
    PNG_SHA256,
    TOKEN_HEADER,
    LosingGateway,
    call_model,
    endpoint,
)

from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.candidate_scope import candidate_invocation_scope
from screamingface_engine.capture_outcomes import (
    CALL_OCCURRENCE_HEADER,
    CaptureTally,
    capture_outcomes,
)
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world import candidate_call_retry, gateway_transport
from screamingface_engine.world.case_file_refs import RunCaseFiles, run_case_files
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

_COPY = "6f1c2b0e-4c0a-4d7e-9a53-2f4f0f3a9b11"
# A second picture, so a Case names two files and the gateway can lose just one of them.
_PIE_BYTES: bytes = b"\x89PNG\r\n\x1a\n" + b"a pie chart, largest slice 42"
_PIE_SHA256: str = hashlib.sha256(_PIE_BYTES).hexdigest()
_PIE_PART: dict[str, Any] = {
    "type": "image_url",
    "image_url": {"url": "data:image/png;base64," + base64.b64encode(_PIE_BYTES).decode("ascii")},
}


@pytest.fixture(autouse=True)
def _waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record each retry's wait instead of sleeping it, with no jitter."""
    waits: list[float] = []

    async def record(_attempt: int, delay: float) -> None:
        waits.append(delay)

    monkeypatch.setattr(gateway_transport, "_wait_to_retry", record)
    monkeypatch.setattr(candidate_call_retry, "_jitter", lambda _low, _high: 0.0)
    return waits


@pytest.fixture
def _usage(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every usage report the transport makes, as keyword dicts."""
    reports: list[dict[str, Any]] = []
    monkeypatch.setattr(
        gateway_transport, "current_usage_sink", lambda: lambda **kw: reports.append(kw)
    )
    return reports


async def test_a_lost_file_is_uploaded_again_and_the_call_repeated_with_the_same_request(
    _usage: list[dict[str, Any]],
) -> None:
    # Example: the gateway restarted between the upload and the call (`lose_before` call 1).
    gateway = LosingGateway(lose_before=lambda n: n == 1)
    async with gateway.client() as client:
        with run_case_files() as run:
            answer: str = await call_model(endpoint(client, blob_refs=True))

    assert answer == "42"
    first, again = gateway.uploads
    assert again.content == first.content == PNG_BYTES
    assert again.headers[TOKEN_HEADER] == run.token
    lost, repeat = gateway.calls
    # INVARIANT: the repeat is the identical request, so the gateway keys it the same and a
    # frozen copy stores it at the same place.
    assert repeat.content == lost.content
    assert dict(repeat.headers) == dict(lost.headers)
    assert f"blob:sha256/{PNG_SHA256}".encode() in repeat.content
    # INVARIANT: the lost try reached no model, so the call's usage is reported once.
    assert len(_usage) == 1


async def test_members_that_lose_one_file_together_share_one_upload_anew() -> None:
    # INVARIANT: 5 members answered `blob_unknown` at once upload the file again ONCE between
    # them (`RunCaseFiles.forget` drops only the exact upload a call relied on).
    gateway = LosingGateway(lose_before=lambda n: n == 1)
    gateway.hold_first_calls(5)
    async with gateway.client() as client:
        handler = endpoint(client, blob_refs=True)
        with run_case_files(), candidate_invocation_scope():
            answers: list[str] = await asyncio.gather(*(call_model(handler) for _ in range(5)))

    assert answers == ["42"] * 5
    assert len(gateway.uploads) == 2
    assert len(gateway.calls) == 10


async def test_a_second_blob_unknown_fails_the_call_as_x_blob_unknown_with_no_other_retry(
    _waits: list[float],
) -> None:
    # The store loses the file before every call: an upload anew cannot help.
    gateway = LosingGateway(lose_before=lambda _n: True)
    async with gateway.client() as client:
        with (
            run_case_files() as run,
            candidate_invocation_scope(),
            pytest.raises(ResolutionError) as failed,
        ):
            await call_model(endpoint(client, blob_refs=True))

    assert failed.value.code == "x.blob_unknown"
    # WHY retryable: the gateway lost the file, it did not refuse it; a later run can succeed.
    assert failed.value.permanent is False
    assert f"sha256/{PNG_SHA256[:12]}" in str(failed.value)
    assert run.token not in str(failed.value)
    # INVARIANT: one upload anew and one repeat; a Candidate retry never repeats a
    # `blob_unknown`, so the bound holds whatever the other retries allow.
    assert len(gateway.uploads) == 2
    assert len(gateway.calls) == 2
    assert _waits == []


async def test_a_capture_run_records_the_repeated_call_once_at_one_occurrence() -> None:
    # INVARIANT: the repeat is the same logical call, so it keeps the occurrence the call took
    # once and the run's tally records one outcome, the stored 200.
    gateway = LosingGateway(lose_before=lambda n: n == 1)
    async with gateway.client() as client:
        handler = endpoint(client, blob_refs=True)
        with (
            request_scope(RequestScope(origin="run", capture=True)),
            capture_outcomes() as tally,
            run_case_files(),
        ):
            _capture_into(tally)
            assert await call_model(handler) == "42"

    lost, repeat = gateway.calls
    assert repeat.headers[CALL_OCCURRENCE_HEADER] == lost.headers[CALL_OCCURRENCE_HEADER]
    (outcome,) = tally.outcomes
    assert (outcome.status, outcome.answered) == ("stored", True)


async def test_a_lost_file_of_two_uploads_both_again_and_the_failure_says_one_of_them(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Example: the Case names a bar chart and a pie chart; the gateway loses only the bar chart,
    # before every call. AIDEV-NOTE: the upload anew forgets every file the call used (the loss
    # is rare and one call cannot tell which file went), so both go up again.
    gateway = LosingGateway(lose_before=lambda _n: True, lost=frozenset({PNG_SHA256}))
    async with gateway.client() as client:
        with (
            caplog.at_level(logging.WARNING, logger=gateway_transport.logger.name),
            run_case_files() as run,
            pytest.raises(ResolutionError) as failed,
        ):
            await call_model(endpoint(client, blob_refs=True), context=_two_picture_case())

    assert [upload.content for upload in gateway.uploads] == [
        PNG_BYTES,
        _PIE_BYTES,
        PNG_BYTES,
        _PIE_BYTES,
    ]
    assert len(gateway.calls) == 2
    # INVARIANT: the gateway still holds the pie chart, so the failure claims only that ONE of
    # the named files was lost, and names each by its digest prefix, never the run token.
    message: str = str(failed.value)
    assert "one of" in message
    assert f"sha256/{PNG_SHA256[:12]}" in message
    assert f"sha256/{_PIE_SHA256[:12]}" in message
    assert run.token not in message
    (warning,) = [record.getMessage() for record in caplog.records if "lost one of" in record.msg]
    assert f"sha256/{PNG_SHA256[:12]}" in warning
    assert f"sha256/{_PIE_SHA256[:12]}" in warning
    assert run.token not in warning


async def test_a_repeat_that_would_outlast_the_deadline_is_not_started() -> None:
    # Example: 30 s left, but one full chat try needs 125 s (60 s execution, 60 s queue, 5 s
    # margin), so after the upload anew the repeat is not sent and the gateway's answer stands.
    gateway = LosingGateway(lose_before=lambda n: n == 1)
    async with gateway.client() as client:
        with (
            request_scope(RequestScope(origin="run", deadline=time.monotonic() + 30.0)),
            run_case_files(),
            pytest.raises(ResolutionError) as failed,
        ):
            await call_model(endpoint(client, blob_refs=True))

    assert len(gateway.calls) == 1
    assert len(gateway.uploads) == 2
    assert failed.value.code == "blob_unknown"
    assert failed.value.permanent is False


def _two_picture_case() -> str:
    """One v2 Case naming two pictures: the bar chart and the pie chart."""
    return json.dumps(
        {
            "schema": CANDIDATE_INPUT_V2_SCHEMA,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Which chart's largest value is 42?"},
                        PICTURE_PART,
                        _PIE_PART,
                    ],
                }
            ],
        },
        separators=(",", ":"),
    )


def _capture_into(tally: CaptureTally) -> None:
    """Play the executor's binding of a capture run whose frozen copy opened."""
    tally.mode, tally.frozen_copy_id = "capture", _COPY


class _OneUpload:
    """A stand-in uploader that answers ``image/png`` after yielding once."""

    def __init__(self) -> None:
        self.count: int = 0

    async def upload(self, digest: str, data: bytes) -> str | None:
        """Count the upload, yield so callers overlap, then answer."""
        self.count += 1
        await asyncio.sleep(0)
        return "image/png"


async def test_forget_drops_only_the_upload_the_call_relied_on() -> None:
    run = RunCaseFiles()
    uploader = _OneUpload()
    stale: dict[str, asyncio.Future[str | None]] = {}
    await run.stored_type(PNG_SHA256, lambda: PNG_BYTES, uploader, stale)
    run.forget(stale)
    fresh: dict[str, asyncio.Future[str | None]] = {}
    await run.stored_type(PNG_SHA256, lambda: PNG_BYTES, uploader, fresh)
    # A sibling that relied on the stale upload forgets late: the fresh one stays.
    run.forget(stale)
    await run.stored_type(PNG_SHA256, lambda: PNG_BYTES, uploader)

    assert uploader.count == 2
    assert fresh[PNG_SHA256] is not stale[PNG_SHA256]

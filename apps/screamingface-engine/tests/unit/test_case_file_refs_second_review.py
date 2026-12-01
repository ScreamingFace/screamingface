"""Case files by blob reference, from the second review of PR 7 (OME-1970, 2026-12-01).

FEATURE: with ``[aigateway] blob_refs`` on, the Engine uploads each Case file once per run and
every chat call carries ``blob:sha256/<hex>``; off, a Case too big to send inline is refused
when its Cases are served (decision 8). These tests pin what the second review found:

- an Imported Board's Cases route applies the same inline-size refusal as a raw Benchmark's,
  reading only the selected Cases;
- a run that ends (normally, by error, by cancellation, or at its terminal frame) waits for each
  upload still in flight and for its decode, so no upload can start after the run;
- an upload the gateway timed out (408 ``blob_upload_timeout``) fails retryable, while 411, 413
  and 422 stay permanent;
- a Case whose base64 is malformed fails the same typed way with the flag on as with it off.

A separate module (append-only gate); the first tests live in ``test_case_file_refs.py`` and
``test_connector_case_file_refs*.py``.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import threading
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any, Literal, cast

import pytest
from case_file_gateway_support import (
    MODEL,
    PNG_BYTES,
    PNG_SHA256,
    PNG_URI,
    FakeGateway,
    call_model,
    endpoint,
    gateway_config,
)

from screamingface_engine.benchmarks import picture_admission
from screamingface_engine.benchmarks.board_store import (
    BOARD_FILE,
    CASES_FILE,
    OFFSETS_FILE,
    IndexedBoard,
    encode_board,
)
from screamingface_engine.benchmarks.case_selection import board_cases_handler
from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.runner import executor as executor_module
from screamingface_engine.runner.main import build_executor
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.case_file_refs import (
    RunCaseFiles,
    current_run_files,
    run_case_files,
)
from screamingface_engine.world.config import AigatewaySection, ModelSpec, WorldConfig
from screamingface_engine.world.connector import AigatewayConfig, build_aigateway_world
from url4.core.errors import ResolutionError
from url4.peer.server import Request
from url4.streaming.interfaces import Completed, Executor

pytestmark = pytest.mark.asyncio

# WHY 0.2 s: long enough that a run which does not wait for its decode has already ended when
# the decode is let go; short enough that a run which does wait ends within the test's budget.
_DECODE_RELEASE_S = 0.2
# WHY 5 s: a bound on every wait on a worker thread, so a broken fix fails instead of hanging.
_THREAD_WAIT_S = 5.0


# --- Finding 1: an Imported Board's Cases route and the inline cap -------------------------------


def _board(tmp_path: Path, *sizes: int) -> IndexedBoard:
    """An indexed Imported Board whose Case inputs are ``sizes`` bytes long (ids from 1)."""
    rows: list[dict[str, Any]] = [
        {"id": n, "case_id": f"c{n}", "input": "x" * size} for n, size in enumerate(sizes, start=1)
    ]
    files = encode_board(rows)
    (tmp_path / BOARD_FILE).write_bytes(files.board)
    (tmp_path / OFFSETS_FILE).write_bytes(files.offsets)
    (tmp_path / CASES_FILE).write_bytes(files.cases)
    return IndexedBoard(tmp_path)


async def _serve_board(cfg: AigatewayConfig, board: IndexedBoard, intent: str) -> str:
    """Serve an Imported Board's Cases route on a world built from ``cfg``, as a run does."""
    async with FakeGateway().client() as client:
        world = await build_aigateway_world(cfg, client=client)
        served: object = board_cases_handler(lambda: board, node=world.node)(
            Request(path="/benchmarks/board/cases", context="", intent=intent, params={})
        )
        assert asyncio.iscoroutine(served)
        return await served


async def test_an_imported_board_refuses_an_oversize_case_a_count_selects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # STORY (decision 8): an Imported Board run with references off and Case 2 over the inline
    # cap would get a 413 on every call; it is refused by name when its Cases are served, as a
    # raw Benchmark's run is. With references on, each call carries a few-byte reference.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 100)
    board: IndexedBoard = _board(tmp_path, 10, 101, 10)

    with pytest.raises(ResolutionError) as refused:
        await _serve_board(gateway_config(), board, "3")
    assert refused.value.code == "intent_error"
    assert refused.value.permanent is True
    assert "Case 2 is 101 bytes" in str(refused.value)

    # Case 2 is past a count of 1, and an Imported Board serves only the counted rows.
    assert [row["id"] for row in json.loads(await _serve_board(gateway_config(), board, "1"))] == [
        1
    ]
    served: str = await _serve_board(gateway_config(blob_refs=True), board, "3")
    assert [row["id"] for row in json.loads(served)] == [1, 2, 3]


async def test_an_imported_board_measures_only_the_cases_an_id_list_selects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # STORY (decision 8): as an operator who picks Cases 1 and 3 of a board by id, an oversize
    # Case 2 I did not pick cannot refuse my run; picking it does, unless references are on.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 100)
    board: IndexedBoard = _board(tmp_path, 10, 101, 10)

    picked: str = await _serve_board(gateway_config(), board, "[1,3]")
    assert [row["id"] for row in json.loads(picked)] == [1, 3]
    with pytest.raises(ResolutionError, match="Case 2 is 101 bytes"):
        await _serve_board(gateway_config(), board, "[2,3]")
    by_reference: str = await _serve_board(gateway_config(blob_refs=True), board, "[2,3]")
    assert [row["id"] for row in json.loads(by_reference)] == [2, 3]


# --- Finding 2: a run waits for its uploads and their decodes before it ends ---------------------


class _HeldDecode:
    """A Case file's decode that blocks its worker thread until let go, as a 15 MB one takes time.

    ``started`` is set when the worker thread begins, ``finished`` when it returns the bytes.
    """

    def __init__(self) -> None:
        self.started: threading.Event = threading.Event()
        self.release: threading.Event = threading.Event()
        self.finished: threading.Event = threading.Event()

    def decode(self) -> bytes:
        """Block until let go (at most ``_THREAD_WAIT_S``), then return the file's bytes."""
        self.started.set()
        self.release.wait(_THREAD_WAIT_S)
        self.finished.set()
        return PNG_BYTES

    def let_go_later(self) -> None:
        """Let the decode finish ``_DECODE_RELEASE_S`` from now, from a timer thread."""
        timer = threading.Timer(_DECODE_RELEASE_S, self.release.set)
        timer.daemon = True
        timer.start()


def _pending_case_file_work() -> list[asyncio.Task[Any]]:
    """This loop's tasks that upload or decode a Case file and have not finished."""
    return [
        task
        for task in asyncio.all_tasks()
        if not task.done()
        and any(
            name in task.get_coro().__qualname__  # type: ignore[union-attr]
            for name in ("_decoded_upload", "to_thread")
        )
    ]


_Exit = Literal["normal", "error", "cancel", "terminal"]


def _run_body(held: _HeldDecode, client_box: list[Any], exit_by: _Exit) -> Callable[..., Any]:
    """A run whose one model call starts an upload, then ends by ``exit_by`` while it is in flight.

    Stands in for `Url4Executor._evaluate_in_copy` so the run's own `_drive` binds and tears
    down the run's Case files. The upload is the real one (`_GatewayUploader`), so a PUT after
    the run would reach the fake gateway's record.
    """

    async def body(*_args: object) -> executor_module._EvalResult:
        """Start the upload, wait until its decode runs, then end the run as asked."""
        run: RunCaseFiles | None = current_run_files()
        assert run is not None
        uploader = gateway_transport._GatewayUploader(client_box[0], run.token)
        call: asyncio.Future[str | None] = asyncio.ensure_future(
            run.stored_type(PNG_SHA256, held.decode, uploader)
        )
        await asyncio.to_thread(held.started.wait, _THREAD_WAIT_S)
        held.let_go_later()
        if exit_by == "cancel":
            # The run is stopped while its call waits on the upload.
            await call
        # The call is gone (a Fusion member cancelled); its upload, shielded, is still in flight.
        call.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await call
        if exit_by == "error":
            raise RuntimeError("a sibling call failed the run")
        return executor_module._EvalResult(body="42")

    return body


async def _end_run(executor: Executor, held: _HeldDecode, exit_by: _Exit) -> None:
    """Drive one run to the end ``exit_by`` names, as the run's consumer would."""

    async def consume() -> None:
        """Read the run's frames, stopping at the terminal one when asked to."""
        frames = cast(AsyncGenerator[Any, None], executor.execute(f"/{MODEL}('ctx')!'go'"))
        async for frame in frames:
            if exit_by == "terminal" and isinstance(frame, Completed):
                # As `lifecycle.run` does: it breaks out on Completed and never resumes.
                await frames.aclose()
                return

    if exit_by == "error":
        with pytest.raises(RuntimeError):
            await consume()
    elif exit_by == "cancel":
        consumer: asyncio.Task[None] = asyncio.create_task(consume())
        await asyncio.to_thread(held.started.wait, _THREAD_WAIT_S)
        await asyncio.sleep(0.05)
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer
    else:
        await consume()


@pytest.mark.parametrize("exit_by", ["normal", "error", "cancel", "terminal"])
async def test_a_run_ends_only_after_its_uploads_and_their_decodes_have_stopped(
    monkeypatch: pytest.MonkeyPatch, exit_by: _Exit
) -> None:
    # INVARIANT (review of #2089): however a run ends, it returns only once no upload task of its
    # own is pending and no decode thread runs, so no Gateway upload starts after the run (and
    # after the world closes its client).
    gateway = FakeGateway()
    held = _HeldDecode()
    config = WorldConfig(
        aigateway=AigatewaySection(
            base_url="http://aigateway.test",
            default_model=MODEL,
            models=(ModelSpec(id=MODEL, web_search=False),),
            blob_refs=True,
        )
    )
    async with gateway.client() as client:
        executor: Executor = build_executor({}, config, client=client)
        # WHY the inner executor: `build_executor` wraps the run's `Url4Executor` in the
        # operation-capturing decorator, and `_drive` (the code under test) is the inner one's.
        inner: executor_module.Url4Executor = executor._inner  # type: ignore[attr-defined]
        monkeypatch.setattr(inner, "_evaluate_in_copy", _run_body(held, [client], exit_by))

        await _end_run(executor, held, exit_by)

        # The run has ended: its decode has finished and nothing of its upload is pending.
        assert held.finished.is_set()
        assert _pending_case_file_work() == []
        # Even once the decode is long done, the cancelled upload never reaches the gateway.
        await asyncio.to_thread(held.release.wait, _THREAD_WAIT_S)
        await asyncio.sleep(0.05)
    assert gateway.uploads == []


async def test_closing_the_run_files_joins_the_decode_and_starts_no_later_upload() -> None:
    # INVARIANT: `aclose` returns only once the decode thread has finished, and an upload asked
    # for after it (a call still running when the run ended) starts nothing.
    held = _HeldDecode()
    gateway = FakeGateway()
    async with gateway.client() as client:
        with run_case_files() as run:
            uploader = gateway_transport._GatewayUploader(client, run.token)
            call: asyncio.Future[str | None] = asyncio.ensure_future(
                run.stored_type(PNG_SHA256, held.decode, uploader)
            )
            await asyncio.to_thread(held.started.wait, _THREAD_WAIT_S)
            held.let_go_later()
            await run.aclose()

            assert held.finished.is_set()
            assert call.cancelled()
            with pytest.raises(asyncio.CancelledError):
                await run.stored_type(PNG_SHA256, lambda: PNG_BYTES, uploader)
    assert gateway.uploads == []


# --- Finding 3: an upload the gateway timed out is retryable ----------------------------------


@pytest.mark.parametrize(
    ("status", "code", "permanent"),
    [
        (408, "blob_upload_timeout", False),
        (411, "aigateway_http_411", True),
        (413, "blob_too_large", True),
        (422, "blob_digest_mismatch", True),
    ],
)
async def test_an_upload_timeout_is_retryable_and_the_size_and_digest_refusals_stay_permanent(
    status: int, code: str, permanent: bool
) -> None:
    # WHY (spec 5.8: blob_upload_timeout is Permanent no): a stalled body is a passing failure,
    # and every call of the run waits on this one upload, so a permanent 408 would fail each of
    # them as never retryable. A file too big, sent with no length, or not hashing to its digest
    # is refused on every try, so those stay permanent.
    gateway = FakeGateway(upload_status=status, upload_code=code)
    async with gateway.client() as client:
        uploader = gateway_transport._GatewayUploader(client, "run-token")
        with pytest.raises(ResolutionError) as refused:
            await uploader.upload(PNG_SHA256, PNG_BYTES)

    assert refused.value.code == code
    assert refused.value.permanent is permanent
    # WHY only for a permanent refusal: it is never sent again; how often a 408 is sent again is
    # the upload retry's rule (OME-1970 PR 8), pinned there.
    if permanent:
        assert len(gateway.uploads) == 1


# --- Finding 4: malformed base64 fails typed, the flag on or off ------------------------------

_PNG_TEXT: str = PNG_URI.partition(",")[2]
_MALFORMED: dict[str, str] = {
    # A character outside the base64 alphabet, the length still a multiple of 4.
    "invalid character": "data:image/png;base64,*" + _PNG_TEXT[1:],
    # Padding that ends a first block, then more data: two files glued.
    "early padding": "data:image/png;base64,AA==" + _PNG_TEXT,
    # The base64 wrapped onto lines, as a mail encoder writes it.
    "wrapped": "data:image/png;base64," + _PNG_TEXT[:8] + "\n" + _PNG_TEXT[8:],
}


def _case_with(uri: str) -> str:
    """One v2 Case: a question and one picture part whose data: URI is ``uri``."""
    return json.dumps(
        {
            "schema": CANDIDATE_INPUT_V2_SCHEMA,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is the height of the tallest bar?"},
                        {"type": "image_url", "image_url": {"url": uri}},
                    ],
                }
            ],
        }
    )


@pytest.mark.parametrize("blob_refs", [False, True])
@pytest.mark.parametrize("malformed", sorted(_MALFORMED))
async def test_a_case_with_malformed_base64_fails_typed_the_same_with_the_flag_on_or_off(
    malformed: str, blob_refs: bool
) -> None:
    # INVARIANT: the reference path never sees a Case file the inline path would refuse. The
    # connector reads the Case's envelope (`candidate_input._data_uri_mime`) before it builds a
    # request, flag on or off, so malformed base64 fails as `invalid_candidate_input`,
    # permanent, with nothing uploaded and no chat call; `_measured`'s own check is never reached.
    uri: str = _MALFORMED[malformed]
    with pytest.raises(ValueError):
        base64.b64decode(uri.partition(",")[2], validate=True)
    gateway = FakeGateway()
    async with gateway.client() as client:
        with run_case_files(), pytest.raises(ResolutionError) as refused:
            await call_model(endpoint(client, blob_refs=blob_refs), _case_with(uri))

    assert refused.value.code == "invalid_candidate_input"
    assert refused.value.permanent is True
    assert gateway.uploads == [] and gateway.calls == []

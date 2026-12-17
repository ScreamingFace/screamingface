"""Mount calls as direct runs, App side (uniform executor PRD 04, contracts.md C2).

The App under test is the real `create_app` with the mounts registered from a fixed table. The
runner is scripted: it "executes" each queued direct run by publishing the frames a worker's
child would, so every answer is driven from a real terminal frame on the stream.
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

from screamingface_engine import job_env
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.rest.mounts import MOUNT_TAG, register_mounts
from screamingface_engine.testing import InMemoryEventStream
from screamingface_engine.world.serving import MountDescriptor, MountTable
from url4.streaming.protocol import (
    ErrorInfo,
    ResultData,
    ResultEvent,
    TerminatedData,
    TerminatedEvent,
)
from url4.streaming.protocol.envelope import source_for
from url4.streaming.protocol.signals import ResultArtifact

pytestmark = pytest.mark.asyncio

EMAIL = {"X-User-Email": "caller@example.com"}
TABLE = MountTable(
    mounts=(
        MountDescriptor("/v1/chat/completions", "endpoint", None),
        MountDescriptor("/v1/benchmarks/data/foo", "data", "application/json"),
    ),
    config_digest="abc",
)
Script = Callable[[str, str], list[Any]]


def _result(topic: str, body: str | None = None, **kwargs: Any) -> ResultEvent:
    return ResultEvent(
        id=f"res-{topic}",
        source=source_for(topic),
        subject=topic,
        data=ResultData(body=body, **kwargs),
    )


def _terminated(topic: str, status: str = "succeeded", **error: Any) -> TerminatedEvent:
    return TerminatedEvent(
        id=f"term-{topic}",
        source=source_for(topic),
        subject=topic,
        data=TerminatedData(
            status=status,  # type: ignore[arg-type]
            error=ErrorInfo(**error) if error else None,
        ),
    )


def _ok(body: str, media_type: str | None = None) -> Script:
    return lambda topic, target: [_result(topic, body, media_type=media_type), _terminated(topic)]


class _Runner:
    """Records what the App queued and plays `script` onto the stream for each direct run."""

    def __init__(self, stream: InMemoryEventStream, script: Script | None, **flags: Any) -> None:
        self._stream, self._script, self._flags = stream, script, flags
        self.scheduled: list[dict[str, Any]] = []
        self.stopped: list[str] = []

    async def schedule(self, topic: str, url4: str, deadline_s: int, **kwargs: Any) -> str:
        if self._flags.get("full"):
            from url4.streaming.interfaces import JobRunnerAtCapacity

            raise JobRunnerAtCapacity(4, 4, retry_after_s=42)
        self.scheduled.append({"topic": topic, "target": url4, "deadline_s": deadline_s, **kwargs})
        if self._script is not None:
            for frame in self._script(topic, url4):
                await self._stream.publish(topic, frame)
        return f"job-{topic}"

    async def stop(self, topic: str) -> None:
        self.stopped.append(topic)

    async def exists(self, topic: str) -> bool:
        return False

    async def status(self, topic: str) -> str:
        return "running"


def _app(
    script: Script | None = None,
    *,
    signing_key: str = "",
    sync_max_wait_s: float = 5.0,
    **flags: Any,
) -> tuple[Any, _Runner]:
    stream = InMemoryEventStream()
    runner = _Runner(stream, script, **flags)
    settings = Settings(
        jwt_secret="mount-secret",
        sync_max_wait_s=sync_max_wait_s,
        artifact_signing_key=signing_key,
    )
    app = create_app(settings, stream=stream, job_runner=runner)  # type: ignore[arg-type]
    register_mounts(app, TABLE)
    return app, runner


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _error(resp: httpx.Response) -> dict[str, Any]:
    return resp.json()["error"]


async def test_mount_call_publishes_direct_run_and_returns_200() -> None:
    """MNT-10 / MC-H2: one direct run on the queue; the handler's body and media type back."""
    app, runner = _app(_ok('{"answer": 42}', "application/json"))
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=('hi')!'answer'", headers=EMAIL)
    assert resp.status_code == 200
    assert resp.json() == {"answer": 42}
    (run,) = runner.scheduled
    assert resp.headers["x-url4-run"] == run["topic"]  # the run behind the answer
    assert run["shape"] == "direct"
    assert run["target"] == "/v1/chat/completions?q=('hi')!'answer'"
    assert run["deadline_s"] == 10  # sync_max_wait_s + 5: never outlives its caller


async def test_a_data_route_without_q_is_served() -> None:
    """MC-D14."""
    app, runner = _app(_ok('{"rows": 1}', "application/json"))
    async with _client(app) as client:
        resp = await client.get("/v1/benchmarks/data/foo", headers=EMAIL)
    assert resp.status_code == 200 and resp.json() == {"rows": 1}
    assert runner.scheduled[0]["target"] == "/v1/benchmarks/data/foo"


async def test_missing_identity_403_nothing_queued() -> None:
    """MNT-12 / MC-D2."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b")
    assert resp.status_code == 403
    assert _error(resp)["code"] == "identity_access_denied"
    assert runner.scheduled == []


async def test_only_verified_identity_reaches_message() -> None:
    """MNT-13 / MC-D3: the identity comes from the verified header reader alone; no other
    inbound header (Cookie, Authorization, URL4-Capability) reaches the run."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        await client.get(
            "/v1/chat/completions?q=(a)!b",
            headers={
                **EMAIL,
                "Cookie": "s=1",
                "Authorization": "Bearer t",
                "URL4-Capability": "tok",
            },
        )
    (run,) = runner.scheduled
    assert run["identity"] == job_env.identity_from_headers(httpx.Headers(EMAIL))
    flat = json.dumps(run, default=str)
    assert "Bearer" not in flat and "s=1" not in flat and "tok" not in flat


async def test_endpoint_without_q_is_400_missing_intent() -> None:
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions", headers=EMAIL)
    assert resp.status_code == 400 and _error(resp)["code"] == "missing_intent"
    assert runner.scheduled == []


async def test_invalid_answer_seed_400() -> None:
    """MNT-21 / MC-D10."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get(
            "/v1/chat/completions?q=(a)!b", headers={**EMAIL, "X-Answer-Seed": "not-a-seed"}
        )
    assert resp.status_code == 400 and _error(resp)["code"] == "malformed_header"
    assert runner.scheduled == []


async def test_target_over_16kib_414() -> None:
    """MNT-22 / MC-D11."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get(f"/v1/chat/completions?q=({'x' * 17000})!b", headers=EMAIL)
    assert resp.status_code == 414
    assert runner.scheduled == []


async def test_admission_503_for_mount_calls() -> None:
    """MNT-23 / MC-D5."""
    app, _ = _app(_ok("x"), full=True)
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 503
    assert resp.headers["retry-after"] == "42"
    assert _error(resp)["code"] == "overloaded"


async def test_bound_elapsed_returns_504_and_stops_run() -> None:
    """MNT-11 / MC-E1 (ans:Q9): the run is stopped BEFORE the answer."""
    app, runner = _app(None, sync_max_wait_s=0.1)
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 504 and _error(resp)["code"] == "timeout"
    assert runner.stopped == [runner.scheduled[0]["topic"]]


@pytest.mark.parametrize(
    ("code", "permanent", "status"),
    [
        ("malformed_source", True, 400),
        ("missing_intent", True, 400),
        ("endpoint_not_found", True, 404),
        ("direct_eval_refused", True, 404),
        ("identity_access_denied", True, 403),
        ("result_too_large", True, 413),
        ("aigateway_transport_error", False, 502),
        ("artifact_spill_failed", True, 502),
        ("timeout", False, 504),
        # Node-tier parity (`send._remap`): a permanent ENGINE/provider code is a 502.
        ("aigateway_http_401", True, 502),
        ("provider_refused", True, 502),
        # A url4 code the node answered 500 stays 500 (test_a_500_with_a_url4_error_code_stays_500).
        ("internal_error", True, 500),
        # url4 2.0 (contracts C8): an unlisted permanent url4 code keeps its class: 422.
        ("quorum_not_met", True, 422),
        ("intent_error", True, 422),
        ("unsupported_mode", True, 501),
    ],
)
async def test_mount_status_mapping_matches_node_tier_table(
    code: str, permanent: bool, status: int
) -> None:
    """MNT-9 / MC-D6: the MNT-C2 table (node-tier statuses) — same status, same `code`."""

    def script(topic: str, target: str) -> list[Any]:
        return [_terminated(topic, "failed", code=code, message="m", permanent=permanent)]

    app, _ = _app(script)
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == status
    assert _error(resp)["code"] == code


async def test_a_run_that_timed_out_is_504() -> None:
    app, _ = _app(lambda topic, _t: [_terminated(topic, "timed_out", code="deadline", message="m")])
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 504


def _artifact(size: int) -> ResultArtifact:
    return ResultArtifact(id="a" * 64, size_bytes=size, sha256="a" * 64)


async def test_result_over_1mib_returns_signed_303() -> None:
    """MNT-15 / MC-H4 (the redeem half is in the integration suite)."""
    big = _artifact(1536 * 1024)

    def script(topic: str, target: str) -> list[Any]:
        return [_result(topic, artifact=big, media_type=None), _terminated(topic)]

    app, _ = _app(script, signing_key="k" * 32)
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 303
    location = resp.headers["location"]
    assert location.startswith(f"/artifacts/{big.id}?exp=") and "&sig=" in location


async def test_no_signing_key_streams_artifact_200() -> None:
    """MNT-17 / MC-D9: without a key a 303 would be unredeemable; the body is served, and the
    unsigned-spill counter rises."""
    big = _artifact(1536 * 1024)
    app, _ = _app(lambda topic, _t: [_result(topic, artifact=big), _terminated(topic)])
    body = b"y" * big.size_bytes
    app.state.artifact_store.content = lambda artifact_id: _stream(body)  # type: ignore[method-assign]
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
        metrics = (await client.get("/metrics")).text
    assert resp.status_code == 200 and len(resp.content) == len(body)
    assert "screamingface_engine_mount_unsigned_spill_total 1.0" in metrics


async def test_openapi_lists_every_mount_with_params_and_responses() -> None:
    """MNT-18 / MC-H1."""
    app, _ = _app(_ok("x"))
    async with _client(app) as client:
        schema = (await client.get("/openapi.json")).json()
    for mount in TABLE.mounts:
        operation = schema["paths"][mount.path]["get"]
        assert operation["tags"] == [MOUNT_TAG]
        assert "q" in [p["name"] for p in operation["parameters"] if p["in"] == "query"]
        assert set(operation["responses"]) >= {
            "200",
            "303",
            "400",
            "403",
            "404",
            "502",
            "503",
            "504",
        }


async def test_openapi_never_cached_without_mounts() -> None:
    """MNT-19 / MC-D8: a schema generated before the mounts must not survive their
    registration."""
    stream = InMemoryEventStream()
    runner: Any = _Runner(stream, None)
    app = create_app(Settings(jwt_secret="mount-secret"), stream=stream, job_runner=runner)
    async with _client(app) as client:
        before = (await client.get("/openapi.json")).json()
        assert "/v1/benchmarks/data/foo" not in before["paths"]
        register_mounts(app, TABLE)
        after = (await client.get("/openapi.json")).json()
    assert "/v1/benchmarks/data/foo" in after["paths"]


async def test_eval_path_is_404_in_production() -> None:
    """MNT-20 / MC-E2: no route for the eval path; nothing is queued."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get("/v1?q=(gpt)!'hi'", headers=EMAIL)
    assert resp.status_code == 404
    assert runner.scheduled == []


async def test_mount_calls_are_counted_by_path_and_status() -> None:
    app, _ = _app(_ok("x"))
    async with _client(app) as client:
        await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
        await client.get("/v1/chat/completions?q=(a)!b")
        metrics = (await client.get("/metrics")).text
    assert (
        'screamingface_engine_mount_calls_total{path="/v1/chat/completions",status="200"} 1.0'
        in metrics
    )
    assert (
        'screamingface_engine_mount_calls_total{path="/v1/chat/completions",status="403"} 1.0'
        in metrics
    )


async def test_disconnect_stops_mount_run_within_1s() -> None:
    """MNT-14 / MC-D4: nobody can attach to a mount run, so a caller that leaves stops it."""
    app, runner = _app(None, sync_max_wait_s=30.0)
    disconnect = asyncio.Event()
    first = [True]

    async def receive() -> dict[str, Any]:
        if first[0]:
            first[0] = False
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        pass

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/v1/chat/completions",
        "raw_path": b"/v1/chat/completions",
        "query_string": b"q=(a)!b",
        "root_path": "",
        "headers": [(b"host", b"test"), (b"x-user-email", b"caller@example.com")],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    call = asyncio.ensure_future(app(scope, receive, send))  # type: ignore[arg-type]
    for _ in range(100):
        if runner.scheduled:
            break
        await asyncio.sleep(0.01)
    disconnect.set()
    await asyncio.wait_for(call, timeout=1.0)
    assert runner.stopped == [runner.scheduled[0]["topic"]]


async def test_result_700kib_returns_inline_200(tmp_path: Any) -> None:
    """MNT-16 / MC-H5: a result over the 512 KiB FRAME cap is spilled by the child, but it is
    under the 1 MiB mount limit, so the App serves it inline — 200, not 303 (ans:Q10)."""
    body = "x" * (700 * 1024)
    path = tmp_path / "result"
    path.write_text(body)
    medium = _artifact(len(body))
    app, _ = _app(
        lambda topic, _t: [_result(topic, artifact=medium), _terminated(topic)],
        signing_key="k" * 32,
    )
    from screamingface_engine.artifacts.ports import LocalFile

    app.state.artifact_store.content = lambda artifact_id: LocalFile(path=path)  # type: ignore[method-assign]
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 200
    assert len(resp.content) == len(body)


def _stream(body: bytes) -> Any:
    from screamingface_engine.artifacts.ports import RemoteStream

    async def _chunks():  # type: ignore[no-untyped-def]
        yield body

    return RemoteStream(stream=_chunks(), size_bytes=len(body))


async def test_a_success_without_its_result_frame_is_502_not_an_empty_200() -> None:
    """Review C3: a reclaimed Result frame must not read as an empty success."""
    app, _ = _app(lambda topic, _t: [_terminated(topic)])
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 502 and _error(resp)["code"] == "result_unavailable"


async def test_a_mount_path_that_cannot_be_a_route_fails_registration() -> None:
    """Review C9: an exact-target data key or a `{` path is refused at startup."""
    stream = InMemoryEventStream()
    runner: Any = _Runner(stream, None)
    app = create_app(Settings(jwt_secret="mount-secret"), stream=stream, job_runner=runner)
    for bad in ("/rows?limit=5", "/a/{b}"):
        with pytest.raises(ValueError, match="cannot be served"):
            register_mounts(app, MountTable((MountDescriptor(bad, "data", None),), None))


async def test_a_mount_call_arms_no_orphan_reaper() -> None:
    """Review C11: nobody attaches to a mount run, and the handler stops it itself — so a call
    leaves nothing for the reaper to watch."""
    app, _ = _app(_ok("x"))
    async with _client(app) as client:
        await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert app.state.reaper is None or not app.state.reaper._deadlines  # noqa: SLF001


async def test_a_wrong_method_on_a_mount_is_the_nodes_405_envelope() -> None:
    """AC14 parity (review C8): url4's `method_not_allowed`, not the framework's `detail`."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.post("/v1/benchmarks/data/foo?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 405
    assert _error(resp)["code"] == "method_not_allowed"
    assert runner.scheduled == []


async def test_two_concurrent_mount_calls_each_carry_their_own_identity() -> None:
    """Parity port (test_two_concurrent_sync_requests_keep_their_own_caller_state): each call
    is its own run message with its own verified identity — nothing shared between them."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        await asyncio.gather(
            client.get("/v1/chat/completions?q=(a)!b", headers={"X-User-Email": "one@x"}),
            client.get("/v1/chat/completions?q=(a)!b", headers={"X-User-Email": "two@x"}),
        )
    identities = sorted(str(run["identity"]) for run in runner.scheduled)
    assert len({run["topic"] for run in runner.scheduled}) == 2
    assert "one@x" in identities[0] + identities[1] and "two@x" in identities[0] + identities[1]
    assert all(("one@x" in i) != ("two@x" in i) for i in identities)


async def test_a_tilde_encoded_model_mount_is_served_with_its_target_unchanged() -> None:
    """Parity port (test_a_colon_bearing_model_id_is_addressable_via_the_tilde_route): the App
    serves the ENCODED route form and queues it as written; the connector in the child decodes
    `~` to `:` (its own tests)."""
    stream = InMemoryEventStream()
    runner = _Runner(stream, _ok("x"))
    app = create_app(Settings(jwt_secret="mount-secret"), stream=stream, job_runner=runner)  # type: ignore[arg-type]
    path = "/huggingface/org/model~novita"
    register_mounts(app, MountTable((MountDescriptor(path, "endpoint", None),), None))
    async with _client(app) as client:
        resp = await client.get(f"{path}?q=('')!'go'", headers=EMAIL)
    assert resp.status_code == 200
    assert runner.scheduled[0]["target"] == f"{path}?q=('')!'go'"


async def test_healthz_reports_the_mount_tables_config_digest() -> None:
    """Parity port (test_the_node_healthz_reports_the_config_file_digest /
    test_the_app_and_the_node_report_one_digest_for_one_file): with the node tier gone, the App
    reports the digest of the config file its mounts came from — the one the workers build."""
    app, _ = _app(_ok("x"))
    async with _client(app) as client:
        health = (await client.get("/healthz")).json()
    assert health["config_digest"] == TABLE.config_digest


async def test_a_gateway_unsupported_content_part_reaches_a_mount_caller_as_422_intent_error() -> (
    None
):
    """OME-1545, spec #1450 §4: the gateway backstop refusal, through the real chain.

    The gateway's 422 is turned into a `ResolutionError` by the real `_raise_for_status`, then
    into an `ErrorInfo` by url4's real `_error_info`, and only then terminates the direct run —
    so the mount caller sees url4's `intent_error` (422) with the gateway's diagnosis kept.
    """
    from screamingface_engine.world.gateway_transport import _raise_for_status
    from url4.core.errors import ResolutionError
    from url4.streaming.lifecycle import _error_info

    gateway_message = "codex cannot accept a file content part: this provider carries no file parts"
    upstream = httpx.Response(
        422,
        json={
            "detail": {
                "code": "unsupported_content_part",
                "provider": "codex",
                "part_type": "file",
                "reason": "this provider carries no file parts",
                "message": gateway_message,
            }
        },
        request=httpx.Request("POST", "http://aigateway.test/v1/chat/completions"),
    )
    with pytest.raises(ResolutionError) as caught:
        _raise_for_status(upstream)
    error = _error_info(caught.value)

    def script(topic: str, target: str) -> list[Any]:
        return [_terminated(topic, "failed", **error.model_dump())]

    app, _ = _app(script)
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 422
    assert _error(resp)["code"] == "intent_error"
    assert _error(resp)["message"] == gateway_message


async def test_a_different_permanent_gateway_code_still_reaches_a_mount_caller_unchanged() -> None:
    """Only `unsupported_content_part` is translated: `provider_refused` stays itself, 502."""
    from screamingface_engine.world.gateway_transport import _raise_for_status
    from url4.core.errors import ResolutionError
    from url4.streaming.lifecycle import _error_info

    upstream = httpx.Response(
        422,
        json={"detail": {"code": "unsupported_message", "message": "the provider refused"}},
        request=httpx.Request("POST", "http://aigateway.test/v1/chat/completions"),
    )
    with pytest.raises(ResolutionError) as caught:
        _raise_for_status(upstream)
    error = _error_info(caught.value)

    def script(topic: str, target: str) -> list[Any]:
        return [_terminated(topic, "failed", **error.model_dump())]

    app, _ = _app(script)
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)
    assert resp.status_code == 502
    assert _error(resp)["code"] == "unsupported_message"
    assert _error(resp)["message"] == "the provider refused"

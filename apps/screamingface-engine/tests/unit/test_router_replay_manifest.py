"""E6-B replay provenance wire contract, before the atomic executor integration."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx
import pytest

from screamingface_engine.capture_outcomes import (
    REPLAY_EXPIRED_TEXT,
    REPLAY_MISS,
    REPLAY_UNAVAILABLE,
)
from screamingface_engine.world import connector, gateway_transport, router_replay_manifest

pytestmark = pytest.mark.asyncio

_REV1 = "sha256:" + "1" * 64
_REV2 = "sha256:" + "2" * 64
_EXACT = (("router_1", _REV1),)


def _row(binding: object, revision: object) -> dict[str, object]:
    return {"binding": binding, "revision": revision}


def _response(payload: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


@dataclass
class _Gateway:
    answer: httpx.Response | BaseException = field(default_factory=lambda: _response({}))
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    async def get(self, path: str, *, headers: dict[str, str]) -> httpx.Response:
        self.requests.append((path, headers))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Gateway]:
    target = _Gateway()
    monkeypatch.setattr(connector, "_gateway_client", lambda node: target)
    monkeypatch.setattr(router_replay_manifest, "current_scope", lambda: "scope")
    monkeypatch.setattr(gateway_transport, "_headers", lambda scope: {"X-Identity": str(scope)})
    monkeypatch.setattr(router_replay_manifest, "current_manifest", lambda: _EXACT)
    yield target


def _assert_error(caught: pytest.ExceptionInfo[BaseException], code: str, text: str) -> None:
    error = caught.value
    assert isinstance(error, gateway_transport.ResolutionError)
    assert (error.code, str(error), error.permanent) == (code, text, True)


async def test_exact_manifest_uses_one_get_with_identity_headers(gateway: _Gateway) -> None:
    gateway.answer = _response({"engine_version": None, "routers": [_row(*_EXACT[0])]})

    await router_replay_manifest.check_replay_manifest(object(), "copy-1")

    assert gateway.requests == [("/v1/frozen-copies/copy-1/provenance", {"X-Identity": "scope"})]
    assert list(inspect.signature(router_replay_manifest.check_replay_manifest).parameters) == [
        "node",
        "copy_id",
    ]


@pytest.mark.parametrize("version", [None, "1.2.3", "x" * 64])
async def test_engine_version_is_validated_but_not_identity(
    gateway: _Gateway, version: str | None
) -> None:
    gateway.answer = _response({"engine_version": version, "routers": [_row(*_EXACT[0])]})

    await router_replay_manifest.check_replay_manifest(object(), "copy")


@pytest.mark.parametrize(
    "payload",
    [
        [],
        "body",
        None,
        {},
        {"engine_version": None},
        {"engine_version": None, "routers": [], "extra": 1},
        {"engine_version": "", "routers": []},
        {"engine_version": "x" * 65, "routers": []},
        {"engine_version": 1, "routers": []},
        {"engine_version": True, "routers": []},
        {"engine_version": None, "routers": None},
        {"engine_version": None, "routers": {}},
        {"engine_version": None, "routers": [_row("router_1", _REV1)] * 257},
        {"engine_version": None, "routers": [[]]},
        {"engine_version": None, "routers": [{"binding": "router_1"}]},
        {"engine_version": None, "routers": [{**_row("router_1", _REV1), "extra": 1}]},
        {"engine_version": None, "routers": [_row(1, _REV1)]},
        {"engine_version": None, "routers": [_row("router_1\n", _REV1)]},
        {"engine_version": None, "routers": [_row("Router_1", _REV1)]},
        {"engine_version": None, "routers": [_row("router_", _REV1)]},
        {"engine_version": None, "routers": [_row("router_1", "sha256:" + "A" * 64)]},
        {"engine_version": None, "routers": [_row("router_1", "sha256:" + "1" * 63)]},
        {"engine_version": None, "routers": [_row("router_1", _REV1 + "\n")]},
        {"engine_version": None, "routers": [_row("router_1", "1" * 64)]},
    ],
)
async def test_malformed_200_is_unavailable(gateway: _Gateway, payload: object) -> None:
    gateway.answer = _response(payload)

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(caught, REPLAY_UNAVAILABLE, "the frozen copy is not available for replay")


async def test_non_json_200_is_unavailable(gateway: _Gateway) -> None:
    gateway.answer = httpx.Response(200, content=b"not json")

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(caught, REPLAY_UNAVAILABLE, "the frozen copy is not available for replay")


@pytest.mark.parametrize(
    "routers",
    [
        [],
        [_row("router_0", _REV1)],
        [_row("router_01", _REV1)],
        [_row("router_1", _REV1), _row("router_1", _REV1)],
        [_row("router_2", _REV2), _row("router_1", _REV1)],
    ],
)
async def test_valid_different_manifest_is_the_fixed_miss(
    gateway: _Gateway, routers: list[dict[str, object]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        router_replay_manifest,
        "current_manifest",
        lambda: (("router_1", _REV1), ("router_2", _REV2)),
    )
    gateway.answer = _response({"engine_version": None, "routers": routers})

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(
        caught, REPLAY_MISS, "the frozen copy was captured with different Router definitions"
    )


async def test_a_duplicate_of_the_only_expected_row_is_still_a_miss(gateway: _Gateway) -> None:
    gateway.answer = _response(
        {"engine_version": None, "routers": [_row(*_EXACT[0]), _row(*_EXACT[0])]}
    )

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(
        caught, REPLAY_MISS, "the frozen copy was captured with different Router definitions"
    )


@pytest.mark.parametrize(
    ("status", "detail", "text"),
    [
        (404, {"code": REPLAY_MISS}, "the frozen copy is not available for replay"),
        (404, {"code": REPLAY_UNAVAILABLE}, "the frozen copy is not available for replay"),
        (404, "Not Found", "the frozen copy is not available for replay"),
        (410, {"code": "frozen_copy_expired"}, REPLAY_EXPIRED_TEXT),
        (401, {"code": "unauthorized"}, "the frozen copy is not available for replay"),
        (403, {"code": "forbidden"}, "the frozen copy is not available for replay"),
        (422, {"code": "bad wire"}, "the frozen copy is not available for replay"),
        (204, {}, "the frozen copy is not available for replay"),
        (201, {}, "the frozen copy is not available for replay"),
        (500, {}, "the frozen copy is not available for replay"),
    ],
)
async def test_non_200_has_only_an_unavailable_outcome(
    gateway: _Gateway, status: int, detail: object, text: str
) -> None:
    gateway.answer = _response({"detail": detail}, status)

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(caught, REPLAY_UNAVAILABLE, text)


@pytest.mark.parametrize("status", [404, 410])
@pytest.mark.parametrize("code", [None, 7, [], {}], ids=["null", "number", "list", "object"])
async def test_malformed_refusal_code_is_unavailable(
    gateway: _Gateway, status: int, code: object
) -> None:
    gateway.answer = _response(
        {"detail": {"code": code, "message": "private gateway text"}}, status
    )

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(caught, REPLAY_UNAVAILABLE, "the frozen copy is not available for replay")
    assert gateway.requests == [("/v1/frozen-copies/copy/provenance", {"X-Identity": "scope"})]


async def test_a_non_200_success_is_unavailable_even_with_valid_wire(gateway: _Gateway) -> None:
    gateway.answer = _response({"engine_version": None, "routers": [_row(*_EXACT[0])]}, 201)

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    _assert_error(caught, REPLAY_UNAVAILABLE, "the frozen copy is not available for replay")


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("private sentinel"),
        httpx.ConnectError("private sentinel"),
        httpx.ReadTimeout("private sentinel"),
    ],
)
async def test_transport_failure_is_unavailable_and_logs_only_type(
    gateway: _Gateway, failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    gateway.answer = failure

    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(gateway_transport.ResolutionError) as caught,
    ):
        await router_replay_manifest.check_replay_manifest(object(), "private-copy")

    _assert_error(caught, REPLAY_UNAVAILABLE, "the frozen copy is not available for replay")
    assert "private sentinel" not in caplog.text and "private-copy" not in caplog.text
    assert type(failure).__name__ in caplog.text
    assert len(gateway.requests) == 1


async def test_cancellation_propagates_unchanged(gateway: _Gateway) -> None:
    gateway.answer = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await router_replay_manifest.check_replay_manifest(object(), "copy")


@pytest.mark.parametrize("manifest", [None, ()])
async def test_no_or_empty_live_manifest_makes_no_request(
    gateway: _Gateway, manifest: tuple[tuple[str, str], ...] | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router_replay_manifest, "current_manifest", lambda: manifest)

    await router_replay_manifest.check_replay_manifest(object(), "copy")

    assert gateway.requests == []


@pytest.mark.parametrize("client", [None, "missing-copy"])
async def test_missing_client_or_copy_is_unavailable(
    gateway: _Gateway, client: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy_id = None if client == "missing-copy" else "copy"
    if client is None:
        monkeypatch.setattr(connector, "_gateway_client", lambda node: None)

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        await router_replay_manifest.check_replay_manifest(object(), copy_id)

    _assert_error(caught, REPLAY_UNAVAILABLE, "the frozen copy is not available for replay")
    assert gateway.requests == []


async def test_expected_manifest_is_read_for_every_invocation(
    gateway: _Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifests = iter([(("router_1", _REV1),), (("router_2", _REV2),)])
    monkeypatch.setattr(router_replay_manifest, "current_manifest", lambda: next(manifests))
    gateway.answer = _response({"engine_version": None, "routers": [_row("router_1", _REV1)]})
    await router_replay_manifest.check_replay_manifest(object(), "one")
    gateway.answer = _response({"engine_version": None, "routers": [_row("router_2", _REV2)]})
    await router_replay_manifest.check_replay_manifest(object(), "two")

    assert [path for path, _ in gateway.requests] == [
        "/v1/frozen-copies/one/provenance",
        "/v1/frozen-copies/two/provenance",
    ]


async def test_exactly_256_router_rows_are_valid_wire(
    gateway: _Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = tuple((f"router_{index}", _REV1) for index in range(256))
    monkeypatch.setattr(router_replay_manifest, "current_manifest", lambda: manifest)
    gateway.answer = _response(
        {"engine_version": None, "routers": [_row(*row) for row in manifest]}
    )

    await router_replay_manifest.check_replay_manifest(object(), "copy")


async def test_replay_module_has_no_direct_url4_import() -> None:
    source = inspect.getsource(router_replay_manifest)
    assert "from url4" not in source and "import url4" not in source

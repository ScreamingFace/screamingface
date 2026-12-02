from __future__ import annotations

import sys
import types

import httpx
import pytest

from screamingface._cache.remote import _raise_for
from screamingface._engine.transport import _problem_parts, _require_success
from screamingface._runtime import server
from screamingface.errors import AuthenticationError, ExecutionError, PlanningError


def _problem(status: int, value: object) -> httpx.Response:
    return httpx.Response(
        status,
        json=value,
        headers={"content-type": "application/problem+json"},
        request=httpx.Request("GET", "https://engine.example/v1/test"),
    )


def _malformed(status: int = 422) -> httpx.Response:
    return httpx.Response(
        status,
        content=b"{",
        headers={"content-type": "application/problem+json"},
        request=httpx.Request("GET", "https://engine.example/v1/test"),
    )


def _plain(status: int, content_type: str, content: str) -> httpx.Response:
    return httpx.Response(
        status,
        content=content,
        headers={"content-type": content_type},
        request=httpx.Request("GET", "https://engine.example/v1/test"),
    )


def test_every_embedded_server_pins_the_qualified_http_parser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configs: list[dict[str, object]] = []

    class Config:
        def __init__(self, _app: object, **options: object) -> None:
            configs.append(options)

    class Recorder:
        def __init__(self, config: object, *, name: str) -> None:
            self.config, self.name = config, name

    uvicorn = types.ModuleType("uvicorn")
    uvicorn.Config = Config  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "uvicorn", uvicorn)
    monkeypatch.setattr(server, "_embedded_server_type", lambda: Recorder)

    server._server(object(), 9105, "AI Gateway")
    server._server(object(), 9106, "Engine")

    assert len(configs) == 2
    assert all(options["http"] == "httptools" for options in configs)
    assert all(options["access_log"] is False for options in configs)


@pytest.mark.parametrize(
    (
        "response",
        "parsed_code",
        "ordinary_error",
        "ordinary_code",
        "cache_error",
        "cache_code",
    ),
    [
        pytest.param(
            _problem(414, {"type": "about:blank", "code": "uri_too_long"}),
            "uri_too_long",
            ExecutionError,
            "uri_too_long",
            PlanningError,
            "uri_too_long",
            id="a",
        ),
        pytest.param(
            _problem(422, {"type": "about:blank"}),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="b",
        ),
        pytest.param(
            _problem(422, {"type": "https://errors.example/refused"}),
            "https://errors.example/refused",
            ExecutionError,
            "https://errors.example/refused",
            PlanningError,
            "https://errors.example/refused",
            id="c",
        ),
        pytest.param(
            _malformed(),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="d1",
        ),
        pytest.param(
            _problem(422, []),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="d2",
        ),
        pytest.param(
            _problem(422, {"type": "about:blank", "code": 7}),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="d3",
        ),
        pytest.param(
            _problem(422, {"type": "https://errors.example/refused", "code": 7}),
            "https://errors.example/refused",
            ExecutionError,
            "https://errors.example/refused",
            PlanningError,
            "https://errors.example/refused",
            id="d4",
        ),
        pytest.param(
            _plain(414, "text/html", "<html>414</html>"),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="e1",
        ),
        pytest.param(
            _plain(431, "text/plain", "too big"),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="e2",
        ),
        pytest.param(
            _plain(400, "text/plain; charset=utf-8", "Invalid HTTP request received."),
            None,
            ExecutionError,
            "execution_failed",
            PlanningError,
            "community_cache_request_refused",
            id="e3",
        ),
        pytest.param(
            _problem(401, {"type": "about:blank"}),
            None,
            AuthenticationError,
            "authentication_failed",
            AuthenticationError,
            "authentication_required",
            id="f",
        ),
    ],
)
def test_problem_code_precedence_is_shared_by_both_callers(
    response: httpx.Response,
    parsed_code: str | None,
    ordinary_error: type[AuthenticationError | ExecutionError],
    ordinary_code: str,
    cache_error: type[AuthenticationError | PlanningError],
    cache_code: str,
) -> None:
    assert _problem_parts(response)[1] == parsed_code

    with pytest.raises(ordinary_error) as ordinary:
        _require_success(response, "read the result")
    assert ordinary.value.code == ordinary_code
    assert ordinary.value.permanent is True

    with pytest.raises(cache_error) as cache:
        _raise_for(response)
    assert cache.value.code == cache_code
    assert cache.value.permanent is True


@pytest.mark.parametrize("field", ["code", "type"])
def test_problem_code_strings_are_not_normalized(field: str) -> None:
    assert _problem_parts(_problem(422, {field: "  "}))[1] == "  "

"""Gateway failure details exposed by plain and streaming chat on the local Engine stack."""

import json
from pathlib import Path

import httpx
import pytest
from test_chat_tools_sdk import HEADERS, MEMBER, QUESTION, _Gateway, _stack


@pytest.mark.parametrize(
    ("upstream_status", "gateway_code", "public_code", "hint"),
    [
        (401, "auth_required", "auth_required", "reconnect"),
        (409, "profile_pending_auth", "profile_pending_auth", "finish connecting"),
        (400, "bad_request", "bad_request", "request"),
        (404, "unsupported_parameters", "unsupported_parameters", "parameters"),
        (400, "incompatible_parameters", "incompatible_parameters", "together"),
        (402, "insufficient_credits", "insufficient_credits", "credits"),
        (429, "rate_limited", "rate_limited", "rate limit"),
        (503, "provider_unavailable", "provider_unavailable", "unavailable"),
        (502, "provider_error", "provider_error", "the model call failed."),
        (502, "private_unknown_code", "internal_error", "request failed"),
    ],
)
def test_chat_explains_gateway_failure(
    tmp_path: Path, upstream_status: int, gateway_code: str, public_code: str, hint: str
) -> None:
    class RefusingGateway(_Gateway):
        async def handle(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                upstream_status,
                json={
                    "detail": {
                        "code": gateway_code,
                        "message": "private provider diagnostic",
                        "provider": "openrouter",
                    }
                },
            )

    for stack in _stack(tmp_path, RefusingGateway(), keepalive_s=15):
        for stream in (False, True):
            response = stack.http.post(
                "/v1/chat/completions",
                headers=HEADERS,
                json={"model": MEMBER, "messages": [QUESTION], "stream": stream},
            )
            assert "private provider diagnostic" not in response.text
            if stream:
                assert response.status_code == 200
                (error,) = [
                    data["error"]
                    for line in response.text.splitlines()
                    if line.startswith("data: {")
                    if "error" in (data := json.loads(line.removeprefix("data: ")))
                ]
                assert error["should_retry"] is False
            else:
                assert response.status_code == 502
                assert response.headers["x-should-retry"] == "false"
                error = response.json()["error"]
            assert error["code"] == public_code
            assert hint in error["message"].lower()

"""The byte budget on the chat route, through the real app (OME-1970, PR 6).

FEATURE: Case files by blob reference (OME-1970, PR 6). A reference call's **resolved size** (its
body plus every reference's ``data:`` URI, PR 5) is what it holds in the gateway-wide byte budget
while it dispatches; ``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES`` sizes the budget.

INVARIANT under test: a reference call holds exactly its resolved size during the provider call
and nothing after it, on success and on an upstream error, and charges 7.7 x that to the memory
total it shares with the file store, given back with its file leases; an inline call holds
nothing; a
reference call larger than the whole budget is the permanent 413 ``request_too_large`` with
nothing sent upstream; the setting is refused below the resolved-size cap, because a request the
gateway accepts would otherwise never fit and could only time out.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aigateway.config import Settings
from aigateway.core.blob_limits import DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES, dispatch_memory_bytes
from aigateway.core.blob_memory import BlobMemoryBudget
from aigateway.core.dispatch_budget import DispatchByteBudget
from aigateway.core.media_store import MediaStore
from tests.unit.test_chat_blob_ref_bounds import (
    BIG_DATA_URI,
    BIG_SHA,
    RESOLVED_CAP,
    _many_refs_body,
    _upload_big,
)
from tests.unit.test_chat_blob_ref_route import CHAT_PATH, RUN_1, _chat, _inline_body
from tests.unit.test_frozen_copy_support import PATCH_TARGET, arrange_provider, chat_response

RUN_TOKEN_HEADER: str = "X-AIGW-Run-Token"
# Two references to the 1,000,008-byte PNG, sent as these exact bytes, so the resolved size is
# known: the body plus, per reference, its data URI less the reference itself.
TWO_REFS: bytes = json.dumps(_many_refs_body(2)).encode("utf-8")
TWO_REFS_RESOLVED: int = len(TWO_REFS) + 2 * (len(BIG_DATA_URI) - len(f"blob:sha256/{BIG_SHA}"))


class BudgetWatcher:
    """Stands in for the Anthropic provider call; notes the bytes the budget holds during it."""

    def __init__(self) -> None:
        """No app yet; the fixture binds it once the client exists."""
        self.budget: DispatchByteBudget | None = None
        self.memory: BlobMemoryBudget | None = None
        self.store: MediaStore | None = None
        self.leased_during: list[int] = []
        self.held_during: list[int] = []
        self.memory_during: list[int] = []
        self.fail: bool = False

    async def __call__(self, body: dict[str, Any]) -> Any:
        """Record the budget's held bytes, then answer (or fail like a broken provider)."""
        assert self.budget is not None
        self.held_during.append(self.budget.held_bytes)
        if self.memory is not None:
            self.memory_during.append(self.memory.held_bytes)
        if self.store is not None:
            self.leased_during.append(self.store.leased_files)
        if self.fail:
            raise RuntimeError("the provider broke")
        return SimpleNamespace(model_dump=lambda: chat_response(f"live-{len(self.held_during)}"))


@pytest.fixture
def watcher(monkeypatch: pytest.MonkeyPatch) -> BudgetWatcher:
    stub = BudgetWatcher()
    monkeypatch.setattr(PATCH_TARGET, stub)
    return stub


@pytest.fixture
def ref_client(
    authenticated_client: TestClient, credential_blobs: Any, watcher: BudgetWatcher
) -> TestClient:
    arrange_provider(authenticated_client, credential_blobs)
    watcher.budget = cast(Any, authenticated_client.app).state.blob_dispatch_budget
    watcher.memory = cast(Any, authenticated_client.app).state.blob_memory
    watcher.store = cast(Any, authenticated_client.app).state.media_store
    return authenticated_client


def _post_two_refs(client: TestClient) -> Any:
    return client.post(
        CHAT_PATH,
        content=TWO_REFS,
        headers={"Content-Type": "application/json", RUN_TOKEN_HEADER: RUN_1},
    )


def test_a_reference_call_holds_its_resolved_size_while_dispatching_and_nothing_after(
    ref_client: TestClient, watcher: BudgetWatcher
) -> None:
    _upload_big(ref_client)

    response = _post_two_refs(ref_client)

    assert response.status_code == 200, response.text[:500]
    assert watcher.held_during == [TWO_REFS_RESOLVED]
    assert watcher.budget is not None and watcher.budget.held_bytes == 0


def test_a_reference_call_gives_its_bytes_back_after_an_upstream_error(
    ref_client: TestClient, watcher: BudgetWatcher
) -> None:
    _upload_big(ref_client)
    watcher.fail = True

    response = _post_two_refs(ref_client)

    assert response.status_code == 502, response.text[:500]
    assert watcher.held_during == [TWO_REFS_RESOLVED]
    assert watcher.budget is not None and watcher.budget.held_bytes == 0


@pytest.mark.parametrize("fails", [False, True])
def test_a_reference_call_charges_the_memory_total_and_gives_all_of_it_back(
    fails: bool, ref_client: TestClient, watcher: BudgetWatcher
) -> None:
    # WHY (review of #2164): the store, the uploads and the calls share one memory total. During
    # the call it holds the stored file plus 7.7 x the resolved size; after it, only the store's
    # charge is left: the call's bytes and its lease on the file both came back.
    _upload_big(ref_client)
    app: Any = cast(Any, ref_client.app)
    at_rest: int = app.state.blob_memory.held_bytes
    assert at_rest == app.state.media_store.held_bytes
    watcher.fail = fails

    response = _post_two_refs(ref_client)

    assert response.status_code == (502 if fails else 200), response.text[:500]
    assert watcher.memory_during == [at_rest + dispatch_memory_bytes(TWO_REFS_RESOLVED)]
    assert watcher.leased_during == [1], "the call held its one file while the provider ran"
    assert app.state.blob_memory.held_bytes == at_rest
    assert app.state.media_store.leased_files == 0
    assert app.state.media_store.retained_bytes == 0


def test_an_inline_call_holds_no_bytes(ref_client: TestClient, watcher: BudgetWatcher) -> None:
    # WHY (decision 6): inline calls are bounded by the 12 MiB body cap and never wait on the
    # byte budget.
    response = _chat(ref_client, _inline_body(), token=None)

    assert response.status_code == 200, response.text[:500]
    assert watcher.held_during == [0]


def test_a_reference_call_larger_than_the_whole_budget_is_refused_413_before_any_provider_call(
    ref_client: TestClient, watcher: BudgetWatcher
) -> None:
    # WHY: it could never fit, so it would only wait out its queue budget. Settings keep the
    # budget at or above the resolved-size cap, so this is the backstop for a budget built
    # smaller; the refusal is the resolved-size cap's own, permanent.
    small: int = TWO_REFS_RESOLVED - 1
    cast(Any, ref_client.app).state.blob_dispatch_budget = DispatchByteBudget(max_bytes=small)
    _upload_big(ref_client)

    response = _post_two_refs(ref_client)

    assert response.status_code == 413, response.text[:500]
    detail: dict[str, Any] = response.json()["detail"]
    assert detail["code"] == "request_too_large"
    assert detail["limit_bytes"] == small
    assert detail["resolved_bytes"] == TWO_REFS_RESOLVED
    assert watcher.held_during == [], "nothing was sent upstream"


# --- the setting -------------------------------------------------------------------------------


@pytest.fixture
def budget_env(monkeypatch: pytest.MonkeyPatch) -> int:
    """Set ``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES`` before the app reads its settings."""
    value: int = 45_000_000
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", str(value))
    return value


def test_the_app_sizes_its_budget_from_the_setting(budget_env: int, ref_client: TestClient) -> None:
    budget: DispatchByteBudget = cast(Any, ref_client.app).state.blob_dispatch_budget
    assert budget.max_bytes == budget_env
    assert budget.held_bytes == 0


def test_the_budget_defaults_to_the_measured_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", raising=False)

    value: int = Settings().blob_dispatch_inflight_max_bytes

    assert value == DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES
    assert value >= RESOLVED_CAP, "one call at the resolved-size cap always fits"


def test_a_budget_below_the_resolved_size_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # WHY: a request at the cap is accepted by the route, then could never fit the budget.
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", str(RESOLVED_CAP - 1))

    with pytest.raises(ValidationError, match="AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES"):
        Settings()


def test_raising_the_resolved_size_cap_over_the_budget_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", str(RESOLVED_CAP))
    monkeypatch.setenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", str(RESOLVED_CAP + 1))

    with pytest.raises(ValidationError, match="AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES"):
        Settings()


def test_a_budget_equal_to_the_resolved_size_cap_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", str(RESOLVED_CAP))

    assert Settings().blob_dispatch_inflight_max_bytes == RESOLVED_CAP

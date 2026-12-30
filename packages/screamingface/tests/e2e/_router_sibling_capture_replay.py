"""A fake Gateway with frozen copies, for the sibling Router replay checks (not a test module).

It adds the frozen-copy routes to ``FakeGateway``: open, capture, seal, provenance and replay. A
classification is scored by the binding in its call key, so siblings that send the same body still
get different answers, and an exchange between them can be seen.

What this does not show: how the real Gateway stores or prices a copy. The entries live in one
dictionary here, and every price is written by the test.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, NamedTuple

import httpx
import pytest
from _multi_router_gateway import CHAT, CLASSIFY, FakeGateway

COPIES = "/v1/frozen-copies"
_KINDS = {CHAT: "chat", CLASSIFY: "classify"}
_REPLAYED_KINDS = {"chat/completions": "chat", "classifications": "classify"}


class EntryKey(NamedTuple):
    """What one stored answer is found by."""

    kind: str
    case_key: str
    binding: str
    occurrence: int
    digest: str


class BoundCall(NamedTuple):
    """One inference call as the Gateway received it: its call key, its copy and its exact body."""

    key: EntryKey
    copy_id: str
    body: bytes


@dataclass
class FrozenCopy:
    """One copy: its entries, and the provenance its seal stated."""

    sealed: bool = False
    provenance: dict[str, Any] = field(default_factory=dict)
    entries: dict[EntryKey, dict[str, Any]] = field(default_factory=dict)

    def classified(self) -> dict[str, EntryKey]:
        """Binding -> the key of its one stored classification."""

        return {key.binding: key for key in self.entries if key.kind == "classify"}


@dataclass
class CopyGateway(FakeGateway):
    """``FakeGateway`` with frozen copies. ``started`` still logs live inference calls only."""

    #: Router binding -> the scores its classification returns.
    bound_scores: dict[str, dict[str, float]] = field(default_factory=dict)
    #: Router binding -> the synthetic price its captured classification states. Empty: no price.
    prices: dict[str, str] = field(default_factory=dict)
    #: False models a store that ignores the binding, so identical bodies share one entry.
    keys_on_binding: bool = True
    copies: dict[str, FrozenCopy] = field(default_factory=dict)
    captured: list[BoundCall] = field(default_factory=list)
    replayed: list[BoundCall] = field(default_factory=list)
    missed: list[EntryKey] = field(default_factory=list)

    async def respond(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        path = request.url.path
        if path == COPIES:
            return self._open(request)
        if path.startswith(f"{COPIES}/"):
            return self._copy_route(request, body)
        answer = await super().respond(request)
        return self._capture(request, body, answer) if path in _KINDS else answer

    # --- capture ----------------------------------------------------------------------------------

    def _open(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST", request.method
        copy_id = str(uuid.uuid4())
        self.copies[copy_id] = FrozenCopy()
        return httpx.Response(201, json={"id": copy_id, "status": "open"})

    def _capture(
        self, request: httpx.Request, body: bytes, answer: httpx.Response
    ) -> httpx.Response:
        kind = _KINDS[request.url.path]
        document = answer.json()
        if kind == "classify":
            document = self._scored(request.headers["X-AIGW-Call-Binding"], document)
        copy_id = request.headers.get("X-AIGW-Frozen-Copy")
        if copy_id is None:
            return httpx.Response(answer.status_code, json=document)
        copy = self.copies[copy_id]
        assert not copy.sealed, "a sealed copy takes no entry"
        assert answer.status_code == 200, "these checks capture successful answers only"
        call = BoundCall(self._key(kind, request, body), copy_id, body)
        self.captured.append(call)
        copy.entries[call.key] = document
        return httpx.Response(200, json=document, headers={"X-AIGW-Capture": "stored"})

    def _scored(self, binding: str, document: dict[str, Any]) -> dict[str, Any]:
        rows = [{"label": k, "score": v} for k, v in self.bound_scores[binding].items()]
        priced = {"_aigw": _live_metadata(self.prices[binding])} if self.prices else {}
        return {**document, "scores": rows, **priced}

    def _key(self, kind: str, request: httpx.Request, body: bytes) -> EntryKey:
        headers = request.headers
        assert "X-AIGW-Call-Attempt" not in headers, "these checks make one Attempt only"
        binding = headers.get("X-AIGW-Call-Binding", "") if self.keys_on_binding else ""
        # The Gateway's own `cache` field is a request option and not part of what was asked.
        asked = {k: v for k, v in json.loads(body).items() if k != "cache"}
        identity = {"kind": kind, "request": asked, **({"binding": binding} if binding else {})}
        return EntryKey(
            kind=kind,
            case_key=headers.get("X-AIGW-Case-Key", ""),
            binding=binding,
            occurrence=int(headers["X-AIGW-Call-Occurrence"]),
            digest=_digest(identity),
        )

    # --- one copy ---------------------------------------------------------------------------------

    def _copy_route(self, request: httpx.Request, body: bytes) -> httpx.Response:
        copy_id, _, action = request.url.path.removeprefix(f"{COPIES}/").partition("/")
        if action == "seal":
            return self._seal(copy_id, body)
        copy = self.copies.get(copy_id)
        if copy is None or not copy.sealed:
            return _refusal("frozen_copy_unavailable")
        return (
            httpx.Response(200, json=copy.provenance)
            if action == "provenance"
            else self._replay(_REPLAYED_KINDS[action], copy_id, request, body)
        )

    def _seal(self, copy_id: str, body: bytes) -> httpx.Response:
        copy = self.copies[copy_id]
        assert not copy.sealed, "a copy is sealed once"
        copy.provenance = json.loads(body)["provenance"]
        copy.sealed = True
        sealed = {"id": copy_id, "status": "sealed", "entries": len(copy.entries)}
        return httpx.Response(200, json=sealed)

    def _replay(
        self, kind: str, copy_id: str, request: httpx.Request, body: bytes
    ) -> httpx.Response:
        call = BoundCall(self._key(kind, request, body), copy_id, body)
        self.replayed.append(call)
        stored = self.copies[copy_id].entries.get(call.key)
        if stored is None:
            self.missed.append(call.key)
            return _refusal("frozen_copy_miss")
        answer = {k: v for k, v in stored.items() if k != "_aigw"}
        answer["_aigw"] = _replay_metadata(_reference(stored))
        headers = {"X-AIGW-Replay": "hit", "X-AIGW-Upstream-Attempts": "0"}
        return httpx.Response(200, json=answer, headers=headers)


def add_engine_metadata(monkeypatch: pytest.MonkeyPatch, site: Path) -> str:
    """Let the Engine read its own version from package metadata under ``site``; return it.

    WHY: this environment imports the Engine from source, so it has no version. The Engine then
    leaves a copy with Routers open, because a seal must state what captured it. Nothing is
    installed: the metadata is one file, on the path until ``monkeypatch`` is undone.
    """

    source = import_module("screamingface_engine").__file__
    assert source is not None
    project = tomllib.loads((Path(source).parents[2] / "pyproject.toml").read_text("utf-8"))
    name, version = project["project"]["name"], project["project"]["version"]
    metadata = site / f"{name.replace('-', '_')}-{version}.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", "utf-8"
    )
    monkeypatch.syspath_prepend(site)
    return version


def _refusal(code: str) -> httpx.Response:
    return httpx.Response(404, json={"detail": {"code": code, "message": code}})


def _digest(identity: Mapping[str, Any]) -> str:
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _live_metadata(amount: str) -> dict[str, Any]:
    """The metadata of a live answer whose one successful attempt states a synthetic price."""

    cost = {"status": "reported", "unit": "openrouter_credits", "amount": amount}
    attempt = {"outcome": "succeeded", "direct_cost": cost}
    return _metadata([attempt], {"status": "miss", "reference": None}, "complete")


def _replay_metadata(reference: dict[str, Any] | None) -> dict[str, Any]:
    """The metadata of a replayed answer: nothing was sent, and the price is the captured one."""

    block = _metadata([], {"status": "hit", "reference": reference}, "not_applicable")
    return {**block, "frozen_copy_replay": True}


def _metadata(
    attempts: list[dict[str, Any]], cache: dict[str, Any], cost_status: str
) -> dict[str, Any]:
    return {
        "usage_accounting": {
            "capture_status": "complete",
            "cache": cache,
            "observed_attempts": len(attempts),
            "rendered_attempts": len(attempts),
            "omitted_attempts": 0,
            "attempts": attempts,
        },
        "request_economics": {
            "observed_new_attempts": len(attempts),
            "direct_cost_status": cost_status,
        },
    }


def _reference(stored: Mapping[str, Any]) -> dict[str, Any] | None:
    """The price the capture recorded, or None: an unpriced answer is unknown, never zero."""

    if "_aigw" not in stored:
        return None
    [attempt] = stored["_aigw"]["usage_accounting"]["attempts"]
    return {"usage": {"status": "unavailable"}, "direct_cost": attempt["direct_cost"]}

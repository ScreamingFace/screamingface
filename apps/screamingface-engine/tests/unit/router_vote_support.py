"""The approved standalone Vote golden (GB rows) through the real Engine world: a role-aware
Gateway and the probes that read FLOOR, the combine call and JOIN while the scope is live.

WHY role-aware: the GB block sends ``selector_1`` with ``max_tokens=16`` and every ``model_N``
with ``max_tokens=64``, so the selector and the ``general`` member share one route. The Model-keyed
``gateway()`` keeps one reply per Model, so a ``general`` member reply would replace the selector's.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import httpx
import pytest
from router_block_support import selector_reply
from router_subset_support import answer, expected_gb_gd, fixture
from router_support import router_gateway
from routing_support import CHAT_PATH, MODELS, PUBLIC, Gateway, Step

from screamingface_engine.combine import builtins
from screamingface_engine.combine.ports import CombineError
from screamingface_engine.combine.registry import OperatorRegistry
from screamingface_engine.operation_calls import OperationCall
from screamingface_engine.operation_provenance import (
    CallOutcome,
    SynthesisReceipt,
    call_outcome,
    recorded_step,
    synthesis_receipt,
)
from screamingface_engine.router_definition import definition_revision
from screamingface_engine.world import combine as world_combine
from screamingface_engine.world import factory, router_floor, router_join

GB = "router_subset_gb_numeric_two"
ROUTER = "router_1"
SELECTOR_TOKENS = 16
MEMBER_TOKENS = 64
BINDINGS = ("selector_1", "model_1", "model_2", "model_3", "synthesis_1")
UNSELECTED = "UNSELECTED-SENTINEL"
_LABEL = {model: label for label, model in MODELS.items()}
_ROLE = {SELECTOR_TOKENS: "selector", MEMBER_TOKENS: "member"}
_SPEC = '\'{"schema":"screamingface.router-spec.v1"'


@dataclass
class RoleGateway(Gateway):
    """A chat reply per (Model, max_tokens); an unscripted chat request gets a 500 and is kept."""

    roles: dict[tuple[str, int], Step] = field(default_factory=dict)
    seen: list[tuple[str, object]] = field(default_factory=list)
    unmatched: list[tuple[str, object]] = field(default_factory=list)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != CHAT_PATH:
            return await super().handle(request)
        self.requests.append(request)
        body = json.loads(request.content)
        model, tokens = str(body.get("model", "")), body.get("max_tokens")
        self.seen.append((model, tokens))
        step = self.roles.get((model, tokens)) if isinstance(tokens, int) else None
        if step is None:
            self.unmatched.append((model, tokens))
            step = httpx.Response(500, json={"detail": "unscripted chat request"})
        return _reply(step, request)

    def label_counts(self) -> dict[str, int]:
        """Chat POSTs per candidate label, as the oracle's ``gateway_chat_posts`` counts them."""
        return dict(Counter(_LABEL.get(model, model) for model, _ in self.seen))

    def role_counts(self) -> dict[tuple[str, str], int]:
        """Chat POSTs per (candidate label, role); the role comes from the request's max_tokens."""
        found = Counter((_LABEL.get(model, model), _role(tokens)) for model, tokens in self.seen)
        return dict(found)


def _reply(step: Step, request: httpx.Request) -> httpx.Response:
    if isinstance(step, BaseException):
        raise step
    if isinstance(step, httpx.Response):
        return step
    return httpx.Response(200, json=step(request))


def _role(tokens: object) -> str:
    known = _ROLE.get(tokens) if isinstance(tokens, int) else None
    return known if known is not None else f"max_tokens={tokens!r}"


def role_gateway(selector: str, members: Mapping[str, str | int]) -> RoleGateway:
    """The selector reply and each member's reply or HTTP refusal; an unset `code` is a sentinel."""
    base = router_gateway()
    roles: dict[tuple[str, int], Step] = {
        (MODELS["general"], SELECTOR_TOKENS): selector_reply(selector),
    }
    replies = dict(members)
    replies.setdefault("code", UNSELECTED)
    for label, reply in replies.items():
        model = MODELS[label]
        roles[(model, MEMBER_TOKENS)] = (
            httpx.Response(reply, json={"detail": "refused"})
            if isinstance(reply, int)
            else answer(model, reply)
        )
    return RoleGateway(top=base.top, script=dict(base.script), roles=roles)


def gb_gateway(row: str) -> RoleGateway:
    """The frozen oracle row's injection, scripted by role."""
    injection = expected_gb_gd(row)["injection"]
    return role_gateway(injection["selector_reply"], injection["members"])


@dataclass
class Probe:
    """What FLOOR received and returned, what the combine core received, and JOIN-time state."""

    incoming: list[str] = field(default_factory=list)
    returned: list[str] = field(default_factory=list)
    combine: list[tuple[dict[str, str], str]] = field(default_factory=list)
    combine_errors: list[str] = field(default_factory=list)
    outcomes: dict[str, list[object] | None] | None = None
    proof: dict[str, object] | None = None
    receipt: SynthesisReceipt | None = None
    synthesis: CallOutcome | None = None


def probe(monkeypatch: pytest.MonkeyPatch, *, panel: Callable[[str], str] | None = None) -> Probe:
    """Spy on FLOOR, the combine core and JOIN; ``panel`` rewrites FLOOR's incoming panel."""
    found = Probe()
    floor, join, run = router_floor.floor, router_join.join, world_combine.run_combine_call

    def floor_spy(call: Any) -> str:
        context = json.loads(call.context)
        found.incoming.append(context["panel"])
        if panel is not None:
            changed = {**context, "panel": panel(context["panel"])}
            call = replace(call, context=json.dumps(changed))
        returned = floor(call)
        found.returned.append(returned)
        return returned

    def run_spy(registry: Any, params: Any, context: str, intent: str, **kwargs: Any) -> Any:
        found.combine.append((dict(params), context))
        try:
            return run(registry, params, context, intent, **kwargs)
        except CombineError as error:
            found.combine_errors.append(error.code)
            raise

    def join_spy(call: Any) -> str:
        found.outcomes = {binding: outcome_view(call_outcome(binding)) for binding in BINDINGS}
        proof = recorded_step("floor", ROUTER)
        found.proof = None if proof is None else json.loads(proof)
        found.receipt = synthesis_receipt(ROUTER)
        found.synthesis = call_outcome("synthesis_1")
        return join(call)

    monkeypatch.setattr(router_floor, "floor", floor_spy)
    monkeypatch.setattr(world_combine, "run_combine_call", run_spy)
    monkeypatch.setattr(router_join, "join", join_spy)
    return found


def outcome_view(outcome: CallOutcome | None) -> list[object] | None:
    return None if outcome is None else [outcome.status, outcome.code, outcome.permanent]


def combine_view(found: Probe, calls: list[OperationCall]) -> dict[str, object]:
    """The one combine call's input bytes and panel, and its evidence or its error."""
    [(_, context)] = found.combine
    encoded = context.encode("utf-8")
    view: dict[str, object] = {
        "bytes": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "panel": json.loads(context)["panel"],
    }
    if found.combine_errors:
        [code] = found.combine_errors
        synthesis = found.outcomes["synthesis_1"] if found.outcomes else None
        view.update(error=code, permanent=None if synthesis is None else synthesis[2])
        return view
    [evidence] = [call.combine for call in calls if call.combine is not None]
    result = evidence.result
    view.update(status=result.status, reason=result.reason, chosen=evidence.chosen)
    view.update(tie=evidence.tie)
    return view


def positions(panel: str) -> list[int]:
    return [row["source_position"] for row in json.loads(panel)]


def at_positions(panel: str, wanted: list[int]) -> str:
    """The same broadcast rows re-serialized by json defaults at other source positions."""
    rows = json.loads(panel)
    moved = [{**row, "source_position": at} for row, at in zip(rows, wanted, strict=True)]
    return json.dumps(moved)


def without_last_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """The GB-fail seam: a world whose combine registry lacks ``last_line@1``."""
    kept = [found for found in builtins.BUILTIN_REGISTRATIONS if found.id != "last_line@1"]
    assert len(kept) == len(builtins.BUILTIN_REGISTRATIONS) - 1
    registry = OperatorRegistry(kept, sources=builtins.BUILTIN_SOURCES)
    monkeypatch.setattr(factory, "BUILTIN_OPERATORS", registry)


def gb_with(quorum: int | str = 2, *, default: bool = False) -> str:
    """GB with another quorum or an authored default, its revision recomputed so ADMIT accepts."""
    source = fixture(GB)
    start = source.index(_SPEC) + 1
    envelope, end = json.JSONDecoder().raw_decode(source, start)
    definition = envelope["definition"]
    definition["quorum"] = quorum
    if default:
        definition["default"] = {"model": PUBLIC, "prompt": None, "params": {}}
        envelope["calls"]["default"] = "model_4"
    envelope["revision"] = definition_revision(definition)
    spec = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return source[:start] + spec + source[end:]


def combine_spec() -> str:
    """The GB synthesizer's combine spec, as the golden carries it."""
    source = fixture(GB)
    start = source.index('\'{"extract"') + 1
    return source[start : source.index("}'", start) + 1]

"""Approved Router subset fixtures through the real Engine world and mock Gateway."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from router_block_support import QUESTION, SCOPE, choice, run_block, selector_reply, world
from router_support import router_gateway
from routing_support import CHAT_PATH, MODELS, PUBLIC, Gateway, chat_answer

from screamingface_engine.benchmarks.picture_admission import run_expression_scope
from screamingface_engine.operation_calls import (
    OperationCall,
    capture_operation_calls,
    capture_request_accounting,
)
from screamingface_engine.operation_provenance import call_outcome
from screamingface_engine.request_scope import request_scope
from screamingface_engine.router_decision import RouterDecision
from screamingface_engine.world.router_steps import ROUTER_ANSWER_ROUTE, compact_json
from url4.core.errors import Url4Error
from url4.dag.attachments import bind_run_files
from url4.wire.subrequest import encode_subrequest

DATA = Path(__file__).parent / "data/combine_contract"
PINS = {
    "router_subset_ga_all": "76caba9b41218dcb04ef8b664f9899b2f82bb549a0105904670e2bef53762dbd",
    "router_subset_ga_numeric_one": (
        "f727a0db854ae4ffc73afa691cf9fdb0eceeac91590b40309f5aa9cab0b653b4"
    ),
    "router_subset_ga_numeric_two": (
        "fb07c14fc684629b1d708e4c088e71dedbc85c7386abe45c50ade4c0bf67104c"
    ),
    "router_subset_gb_numeric_two": (
        "ae6600fd6715e548422c1ffa66acdd20cba27fe3a047939ca995b66cf1a28b79"
    ),
    "router_subset_gd_default": "f567a3529adac2536371f16a88528e718cc25b018ae11dd1dc3a5bb4e531590a",
}


def fixture(name: str) -> str:
    import hashlib

    raw = (DATA / f"{name}.url4").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == PINS[name]
    return raw.decode("utf-8")


def expected(row: str) -> dict[str, Any]:
    data = json.loads((DATA / "router_subset_expected.json").read_text("utf-8"))
    return next(item for item in data["rows"] if item["row"] == row)


def expected_gb_gd(row: str) -> dict[str, Any]:
    data = json.loads((DATA / "router_subset_gb_gd_expected.json").read_text("utf-8"))
    return next(item for item in data["rows"] if item["row"] == row)


def answer(model: str, text: str) -> Any:
    return lambda _request: {**chat_answer(model), "choices": [choice(text)]}


@dataclass
class OrderedGateway(Gateway):
    after: dict[str, str] = field(default_factory=dict)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        model_id = json.loads(request.content).get("model", "") if request.content else ""
        waits = self.after.get(model_id)
        if waits is not None:
            async with asyncio.timeout(2):
                while call_outcome(waits) is None:
                    await asyncio.sleep(0)
        return await super().handle(request)


def gateway(
    selector: str = "code, math",
    members: Mapping[str, str | int] | None = None,
    writer: str | int = "written",
    after: Mapping[str, str] | None = None,
) -> OrderedGateway:
    replies = {"code": "4", "math": "x = 2"} if members is None else dict(members)
    base = router_gateway()
    waits = {MODELS.get(label, label): binding for label, binding in (after or {}).items()}
    found = OrderedGateway(top=base.top, script=dict(base.script), after=waits)
    found.script[(CHAT_PATH, MODELS["general"])] = selector_reply(selector)
    for label, reply in {**replies, PUBLIC: writer}.items():
        model = MODELS.get(label, label)
        found.script[(CHAT_PATH, model)] = (
            httpx.Response(reply, json={"detail": "refused"})
            if isinstance(reply, int)
            else answer(model, reply)
        )
    return found


def inline(block: str) -> str:
    prefix = f"question:0.0:'{QUESTION}', "
    assert block.count(prefix) == 1
    return block.replace(prefix, "", 1).replace("q=({input: '$question'})", "q=($input)", 1)


async def run_inline(gateway: Gateway, block: str) -> tuple[object, list[Any], list[OperationCall]]:
    intent = inline(block)
    context = compact_json({"input": QUESTION})
    target = encode_subrequest(ROUTER_ANSWER_ROUTE, context, intent, ())
    async with world(gateway) as node:
        with (
            request_scope(SCOPE),
            capture_request_accounting() as accounting,
            capture_operation_calls() as calls,
            run_expression_scope(target),
            bind_run_files(()),
        ):
            try:
                value: object = await node.fetch(target, relative=True)
            except Url4Error as exc:
                value = exc
    return value, list(accounting), list(calls)


async def run_direct(gateway: Gateway, name: str) -> tuple[object, list[OperationCall]]:
    return await run_block(gateway, fixture(name))


async def run_source(gateway: Gateway, source: str) -> tuple[object, list[OperationCall]]:
    return await run_block(gateway, source)


def router_records(calls: list[OperationCall]) -> list[RouterDecision]:
    return [call.router for call in calls if call.router is not None]


def chat_models(gateway: Gateway) -> list[str]:
    return [
        json.loads(request.content)["model"]
        for request in gateway.requests
        if request.url.path == CHAT_PATH
    ]


def writer_outputs(gateway: Gateway) -> str:
    body = writer_request(gateway)
    return json.loads(body["messages"][1]["content"])["outputs"]


def writer_request(gateway: Gateway) -> dict[str, Any]:
    [body] = [
        json.loads(request.content)
        for request in gateway.requests
        if request.url.path == CHAT_PATH and json.loads(request.content)["model"] == PUBLIC
    ]
    return body

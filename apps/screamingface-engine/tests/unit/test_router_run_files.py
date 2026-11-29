"""Router ADMIT admits a run's files for the Models its occurrence can call (OME-1809, C4).

FEATURE: image and PDF inputs; a url4 run's files reach no model that cannot read them.
STORY: as a caller who attaches a picture or a PDF to a run whose Router block is not literal in
the run's url4 text (composed at run time from text parts, or reached through an encoded
subrequest), I get the run check's one permanent ``intent_error`` before any classifier or model
call, accounting or Router record, exactly as when the block is literal.
INVARIANT: one ``/v1/models`` read per run, shared by the run check and every Router's ADMIT.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from router_block_support import PNG, SCOPE, block, chats, selector_reply
from router_support import (
    BINDING,
    QUESTION,
    ROUTES,
    ClassifierPort,
    case,
    fixed_definition,
    llm_definition,
    model,
    regex_definition,
    router_gateway,
    scoped,
    spec_text,
    subset_definition,
    text,
)
from routing_support import CHAT_PATH, GATEWAY_TOML, MODELS, PROFILE_TOML, PUBLIC, Gateway
from routing_support import world_config as parse_world

from screamingface_engine.benchmarks.picture_admission import (
    admit_run_attachments,
    run_expression_scope,
)
from screamingface_engine.operation_calls import (
    capture_operation_calls,
    capture_request_accounting,
)
from screamingface_engine.request_scope import request_scope
from screamingface_engine.world.candidate_adapter import install_candidate_invocation
from screamingface_engine.world.factory import build_world
from screamingface_engine.world.router_admit import RouterPorts, admit, canonical_models
from screamingface_engine.world.router_steps import StepCall
from url4 import Attachment
from url4.core.errors import ResolutionError
from url4.dag import run as url4_run
from url4.dag.attachments import bind_run_files
from url4.peer.server import Url4Node
from url4.wire.subrequest import quote_prompt

# WHY a run text naming no model: it stands for a run whose Router block the run check cannot
# see (composed from `$p1$p2`, or inside an encoded subrequest); only ADMIT knows its Models.
HIDDEN = "(note:0.0:'a block composed at run time')!'$note'"
VISIBLE_CODE = f"(v:0.0:/{MODELS['code']}?q=('x')!'')!'$v'"
SEEING = ["text", "image", "pdf"]
EVERY = (*MODELS.values(), PUBLIC)
# WHY (OME-873): the gateway spells this id with `:`, its url4 route spells `~`.
COLON, COLON_ROUTE = "ollama/llama3:8b", "ollama/llama3~8b"
COLON_TOML = f'\n[[aigateway.models]]\nid = "{COLON_ROUTE}"\nweb_search = false\n'
CANDIDATE = "/benchmarks/candidate?web_search=false&q=({input: 'x'})!"


def attachment(body: bytes, media_type: str) -> Attachment:
    digest = "sha256:" + hashlib.sha256(body).hexdigest()
    return Attachment(digest=digest, media_type=media_type, body=body)


PICTURE = attachment(PNG, "image/png")
PDF = attachment(b"%PDF-1.4", "application/pdf")


def gateway(*blind: str, takes: Sequence[str] = ("text",), extra: Sequence[str] = ()) -> Gateway:
    """A Router Gateway whose model list gives every model all inputs, and ``blind`` ones only
    ``takes``. Every chat Model is listed: an unlisted private one is never named (OME-1770)."""
    listed = [
        {"id": name, "input_modalities": list(takes if name in blind else SEEING)}
        for name in (*EVERY, *extra)
    ]
    routed = router_gateway()
    routed.script[("/v1/models", "")] = lambda _request: {"object": "list", "data": listed}
    return routed


def run(
    gw: Gateway,
    executed: str,
    *,
    seen: str | None = None,
    files: tuple[Attachment, ...] = (PICTURE,),
    toml: str = GATEWAY_TOML + PROFILE_TOML,
) -> tuple[object, list[Any], list[Any]]:
    """Run ``executed`` on a Gateway world whose run binds ``seen`` as its url4 text."""

    async def scenario() -> tuple[object, list[Any], list[Any]]:
        async with gw.client() as client:
            node, aclose = await build_world(env={}, config=parse_world(toml), client=client)
            assert isinstance(node, Url4Node)
            install_candidate_invocation(node)  # as a Benchmark world does
            try:
                with (
                    request_scope(SCOPE),
                    capture_operation_calls() as recorded,
                    capture_request_accounting() as accounted,
                    run_expression_scope(executed if seen is None else seen),
                    bind_run_files(files),
                ):
                    try:
                        value: object = await url4_run(executed, io=node)
                    except ResolutionError as exc:
                        value = exc
                    return value, list(recorded), list(accounted)
            finally:
                if aclose is not None:
                    await aclose()

    return asyncio.run(scenario())


def model_reads(gw: Gateway) -> int:
    return sum(1 for request in gw.requests if request.url.path == "/v1/models")


def assert_refused(outcome: tuple[object, list[Any], list[Any]], gw: Gateway, says: str) -> None:
    value, recorded, accounted = outcome
    assert isinstance(value, ResolutionError), value
    assert value.code == "intent_error" and value.permanent is True
    assert says in str(value)
    assert [request.url.path for request in gw.requests if request.method == "POST"] == []
    assert accounted == []
    assert [call for call in recorded if call.router is not None or call.is_provider] == []
    assert model_reads(gw) == 1


ALL_MODELS = ", ".join(sorted(MODELS.values()))


def selector_on(name: str) -> dict[str, Any]:
    definition = llm_definition()
    definition["classifier"]["model"] = model(name, max_tokens="16")
    return definition


def model_synthesis() -> dict[str, Any]:
    definition = subset_definition()
    definition["synthesizer"] = {"kind": "model", "model": model(PUBLIC)}
    return definition


def candidate_run(recipe: str, form: str) -> str:
    """``recipe`` as a Candidate: quoted literally, or composed at run time from two parts."""
    if form == "quoted":
        return CANDIDATE + quote_prompt(recipe)
    half = len(recipe) // 2
    parts = f"p1:0.0:{quote_prompt(recipe[:half])}, p2:0.0:{quote_prompt(recipe[half:])}"
    return f"({parts}, a:0.0:{CANDIDATE}'$p1$p2')!'$a'"


@pytest.mark.parametrize("form", ["quoted", "split"])
def test_a_candidate_router_block_refuses_a_picture_its_models_cannot_take(form: str) -> None:
    gw = gateway(*MODELS.values())
    recipe = block(regex_definition(), "a code question")

    outcome = run(gw, candidate_run(recipe, form))

    assert_refused(outcome, gw, f"cannot take images: {ALL_MODELS}.")


@pytest.mark.parametrize(
    "definition",
    [fixed_definition(), llm_definition(), regex_definition()],
    ids=["fixed", "llm", "regex"],
)
def test_a_router_the_run_text_does_not_name_refuses_before_any_call(
    definition: dict[str, Any],
) -> None:
    gw = gateway(*MODELS.values())

    assert_refused(run(gw, block(definition), seen=HIDDEN), gw, f"images: {ALL_MODELS}.")


@pytest.mark.parametrize(
    ("definition", "blind"),
    [
        (selector_on(PUBLIC), PUBLIC),
        (fixed_definition(), MODELS["math"]),
        (fixed_definition(default=model(PUBLIC)), PUBLIC),
        (model_synthesis(), PUBLIC),
    ],
    ids=["selector", "candidate", "default", "model-synthesizer"],
)
def test_each_chat_role_alone_text_only_refuses(definition: dict[str, Any], blind: str) -> None:
    gw = gateway(blind)

    assert_refused(run(gw, block(definition), seen=HIDDEN), gw, f"images: {blind}.")


def test_a_pdf_a_hidden_router_model_cannot_take_is_refused_with_the_pdf_sentence() -> None:
    gw = gateway(MODELS["code"], takes=("text", "image"))

    outcome = run(gw, block(fixed_definition()), seen=HIDDEN, files=(PDF,))

    assert_refused(outcome, gw, f"cannot take PDFs: {MODELS['code']}.")


def test_a_visible_model_and_a_hidden_router_share_one_model_list_read() -> None:
    gw = gateway(MODELS["math"])

    outcome = run(gw, block(fixed_definition()), seen=VISIBLE_CODE)

    assert_refused(outcome, gw, f"cannot take images: {MODELS['math']}.")


def test_a_colon_model_is_matched_through_its_tilde_route() -> None:
    gw = gateway(COLON, extra=(COLON,))
    recipe = block(fixed_definition(default=model(COLON))).replace(f"/{COLON}?", f"/{COLON_ROUTE}?")

    outcome = run(gw, recipe, seen=HIDDEN, toml=GATEWAY_TOML + COLON_TOML + PROFILE_TOML)

    assert_refused(outcome, gw, f"cannot take images: {COLON}.")


@pytest.mark.parametrize(
    ("definition", "chosen"),
    [(fixed_definition(), "code"), (regex_definition(), "math"), (llm_definition(), "math")],
    ids=["fixed", "regex", "llm"],
)
def test_a_hidden_router_whose_models_see_answers_as_before(
    definition: dict[str, Any], chosen: str
) -> None:
    gw = gateway()
    gw.script[(CHAT_PATH, MODELS["general"])] = selector_reply("math")
    selector = [MODELS["general"]] if definition["classifier"]["source"] == "llm" else []

    value, recorded, _ = run(gw, block(definition), seen=HIDDEN)

    assert isinstance(value, str) and chats(gw) == [*selector, MODELS[chosen]]
    assert len([call for call in recorded if call.router is not None]) == 1
    assert model_reads(gw) == 1


@pytest.mark.parametrize(
    "files", [(), (attachment(b"notes", "text/plain"),)], ids=["no-file", "text-file"]
)
def test_a_run_with_no_picture_or_pdf_reads_no_model_list(files: tuple[Attachment, ...]) -> None:
    gw = gateway(*EVERY)

    value, _, _ = run(gw, block(fixed_definition()), seen=HIDDEN, files=files)

    assert isinstance(value, str) and chats(gw) == [MODELS["code"]] and model_reads(gw) == 0


@pytest.mark.parametrize(
    ("definition", "extra"),
    [
        (fixed_definition(), ()),
        (regex_definition(), ()),
        (selector_on(PUBLIC), (PUBLIC,)),
        (fixed_definition(default=model(PUBLIC)), (PUBLIC,)),
        (model_synthesis(), (PUBLIC,)),
    ],
    ids=["fixed-scoring-excluded", "regex", "selector", "default", "model-synthesizer"],
)
def test_admit_names_every_chat_model_of_its_occurrence(
    definition: dict[str, Any], extra: tuple[str, ...]
) -> None:
    named: list[frozenset[str]] = []

    async def no_files() -> None:
        return None

    async def model_files(models: frozenset[str]) -> None:
        named.append(models)

    async def scenario() -> str:
        async with router_gateway().client() as client:
            models = canonical_models(ROUTES)
            ports = RouterPorts(client=client, models=models, classify=ClassifierPort())
            step = text({"input": QUESTION})
            call = StepCall(context=step, intent=spec_text(definition), params=BINDING)
            with case():
                return await admit(ports, call, no_files, model_files)

    scoped(scenario)

    assert named == [frozenset((*MODELS.values(), *extra))]


class _Sight:
    """A gateway's model list behind a gate, counting its reads (a `ModelSightReader`)."""

    def __init__(self, *blind: str) -> None:
        self.blind, self.reads = blind, 0
        self.reading, self.gate = asyncio.Event(), asyncio.Event()

    def model_routes(self) -> Mapping[str, str]:
        return {"/" + name: name for name in EVERY}

    async def input_modalities(self) -> Mapping[str, Sequence[str]]:
        self.reads += 1
        self.reading.set()
        await self.gate.wait()
        return {name: ["text"] if name in self.blind else SEEING for name in EVERY}


def test_concurrent_routers_share_one_read_that_a_cancelled_waiter_does_not_cancel() -> None:
    sight = _Sight()

    async def scenario() -> bool:
        with run_expression_scope(HIDDEN):
            first, second, third = (
                asyncio.ensure_future(
                    admit_run_attachments(
                        sight, (PICTURE,), default_route=None, models=frozenset({name})
                    )
                )
                for name in (MODELS["code"], MODELS["math"], PUBLIC)
            )
            await sight.reading.wait()
            first.cancel()
            sight.gate.set()
            await asyncio.gather(second, third)
            await asyncio.sleep(0)
            return first.cancelled()

    assert asyncio.run(scenario()) is True
    assert sight.reads == 1


def test_the_run_checks_refusal_reaches_a_router_waiter_as_the_same_exception() -> None:
    sight = _Sight(MODELS["code"], MODELS["math"])
    sight.gate.set()

    async def scenario() -> tuple[BaseException | None, BaseException | None]:
        with run_expression_scope(VISIBLE_CODE):
            plain = admit_run_attachments(sight, (PICTURE,), default_route=None)
            router = admit_run_attachments(
                sight, (PICTURE,), default_route=None, models=frozenset({MODELS["math"]})
            )
            return await asyncio.gather(plain, router, return_exceptions=True)

    plain, router = asyncio.run(scenario())

    assert isinstance(plain, ResolutionError) and router is plain
    assert MODELS["code"] in str(plain) and MODELS["math"] not in str(plain)
    assert sight.reads == 1

"""E6-B declaration scanning and the pre-execution effect boundary."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from router_block_support import QUESTION, SCOPE, block, world
from router_support import admit_step, fixed_definition, router_gateway, spec_text

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import (
    MEMBER_ROUTE as CORRECTIVE_MEMBER_ROUTE,
)
from screamingface_engine.benchmarks.ensemble.policy import ROLE_ROUTE as CORRECTIVE_ROLE_ROUTE
from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.request_scope import request_scope
from screamingface_engine.runner import executor as executor_module
from screamingface_engine.runner.executor import ResultSink, RunShape, Url4Executor
from screamingface_engine.world import gateway_endpoints, router_admit
from screamingface_engine.world.chat_turn import tools_expression
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import inspect_router_declarations
from screamingface_engine.world.router_definition_set import (
    CallObservation,
    bind_declarations,
    current_manifest,
    freeze_declarations,
)
from screamingface_engine.world.router_spec import DEFINITION_INVALID
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE, ROUTER_ANSWER_ROUTE
from url4.core.errors import ErrorCode, ParseError, ResolutionError
from url4.io.static import StaticIOLayer
from url4.peer.server import Request, Url4Node
from url4.streaming.interfaces import Completed
from url4.wire.subrequest import quote_prompt as quote


def test_a_real_router_block_has_one_definition_static_site() -> None:
    definition = fixed_definition()
    declarations = inspect_router_declarations(block(definition), chat=False)

    assert tuple(declarations.by_binding) == ("router_1",)
    assert declarations["router_1"].revision is not None


def test_router_free_dynamic_work_keeps_an_empty_set() -> None:
    text = "(recipe=/planner()!'make', /eval(q='hi')!'$recipe')!'top'"
    assert len(inspect_router_declarations(text, chat=False)) == 0


def test_a_known_dynamic_admit_refuses_but_a_malformed_root_keeps_an_empty_set() -> None:
    dynamic = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=()!'$input'"
    with pytest.raises(RunnerRequestError) as caught:
        inspect_router_declarations(dynamic, chat=True)
    assert caught.value.code == DEFINITION_INVALID
    assert len(inspect_router_declarations("(", chat=False)) == 0


def test_node_eval_text_and_member_intent_are_runtime_only() -> None:
    site = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=()!'{{}}'"
    node_eval = f"(c:0.0:{quote(site)}, x:0.0:/v1($c)!'$1')!'$x'"
    member = f"/ensemble/router/v1/member?binding=router_1&q=()!'{site}'"

    assert len(inspect_router_declarations(node_eval, chat=False)) == 0
    assert len(inspect_router_declarations(member, chat=False)) == 0


def test_active_membership_allows_exact_admit_and_rejects_changed_bytes_before_gateway() -> None:
    intent = spec_text(fixed_definition())
    observation = CallObservation(
        (("dep", "admit"),),
        ROUTER_ADMIT_ROUTE,
        (("binding", "router_1"),),
        intent,
        intent,
        False,
        "local_expression",
        False,
    )
    declarations = freeze_declarations((observation,))

    with bind_declarations(declarations):
        assert admit_step(router_gateway(), intent)

    gateway = router_gateway()
    with bind_declarations(declarations), pytest.raises(RunnerRequestError) as caught:
        admit_step(gateway, intent + " ")
    assert caught.value.code == DEFINITION_INVALID
    assert gateway.calls() == []


@pytest.mark.asyncio
async def test_a_duplicate_binding_refuses_before_sink_or_world_and_records_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = "/ensemble/router/v1/admit?binding=router_1&q=()!'{}'"
    expression = f"({first}, {first})!'done'"
    sink_check = AsyncMock()
    world = AsyncMock()
    monkeypatch.setattr(executor_module, "_check_sink", sink_check)
    runner = Url4Executor(
        io=StaticIOLayer({}),
        result_sink=cast(ResultSink, object()),
    )
    monkeypatch.setattr(runner, "_resolve_world", world)

    with pytest.raises(ResolutionError) as caught:
        async for _ in runner.execute(expression):
            pass

    assert caught.value.code == DEFINITION_INVALID and caught.value.permanent
    summary = runner.last_summary()
    assert summary is not None and summary.error_code == DEFINITION_INVALID
    sink_check.assert_not_awaited()
    world.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_pre_sink_runner_refusal_is_converted_to_resolution_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = Url4Executor(io=StaticIOLayer({}))
    # The real surrogate case is pinned in the pure scanner test. This row pins executor conversion.
    monkeypatch.setattr(
        gateway_endpoints,
        "inspect_router_declarations",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RunnerRequestError("invalid Router definition", code=DEFINITION_INVALID, permanent=True)
        ),
    )

    with pytest.raises(ResolutionError) as caught:
        async for _ in runner.execute("/unused()!'x'"):
            pass
    assert caught.value.code == DEFINITION_INVALID and caught.value.permanent
    summary = runner.last_summary()
    assert summary is not None and summary.error_code == DEFINITION_INVALID


def _runtime_router_block() -> str:
    expression = block(fixed_definition()).replace(f"question:0.0:'{QUESTION}', ", "")
    return expression.replace("q=({input: '$question'})", "q=($input)")


@pytest.mark.parametrize("recovery", ["optional", "iteration"])
@pytest.mark.asyncio
async def test_recovered_c13_membership_failure_terminates_the_run(
    monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    files = AsyncMock(side_effect=AssertionError("run files reached"))
    published = Mock(side_effect=AssertionError("C5 publication reached"))
    monkeypatch.setattr(gateway_endpoints, "admit_run_files", files)
    monkeypatch.setattr(router_admit, "remember", published)
    gateway = router_gateway()
    async with world(gateway) as node:

        async def recipe(_request: Request) -> str:
            return _runtime_router_block()

        async def items(_request: Request) -> str:
            return '["one"]'

        node.endpoint("/runtime-recipe")(recipe)
        node.endpoint("/items")(items)
        call = f"{ROUTER_ANSWER_ROUTE}({{input: {quote(QUESTION)}}})!'$recipe'"
        recovered = (
            f"guarded:0.0:{call};optional"
            if recovery == "optional"
            else f"rows:0.0:/items()!''*(answer:0.0:{call})!'$answer';iteration.on_error=collect"
        )
        expression = f"(recipe:0.0:/runtime-recipe()!'', {recovered}, safe:0.0:'safe')!'$safe'"
        assert len(inspect_router_declarations(expression, chat=False)) == 0
        runner = Url4Executor(io=node)
        frames: list[object] = []

        with pytest.raises((RunnerRequestError, ResolutionError)) as caught:
            async for frame in runner.execute(expression):
                frames.append(frame)

    assert caught.value.code == DEFINITION_INVALID and caught.value.permanent
    assert not any(isinstance(frame, Completed) for frame in frames)
    summary = runner.last_summary()
    assert summary is not None and (summary.outcome, summary.error_code) == (
        "failed",
        DEFINITION_INVALID,
    )
    assert gateway.calls() == []
    files.assert_not_awaited()
    published.assert_not_called()


@pytest.mark.asyncio
async def test_an_ordinary_optional_failure_still_completes() -> None:
    runner = Url4Executor(io=StaticIOLayer({}))
    frames = [
        frame
        async for frame in runner.execute("(missing:0.0:/missing;optional, ok:0.0:'ok')!'$ok'")
    ]

    assert any(isinstance(frame, Completed) for frame in frames)
    summary = runner.last_summary()
    assert summary is not None and summary.outcome == "succeeded"


@pytest.mark.parametrize(
    "route",
    [CANDIDATE_ROUTE, CORRECTIVE_MEMBER_ROUTE, CORRECTIVE_ROLE_ROUTE, ROUTER_ANSWER_ROUTE],
)
def test_the_closed_evaluator_map_recurses_into_all_four_routes(route: str) -> None:
    expression = f"{route}()!{quote(block(fixed_definition()))}"
    declarations = inspect_router_declarations(expression, chat=False)
    assert tuple(declarations.by_binding) == ("router_1",)


def test_shared_alias_is_one_site_but_equal_literal_copies_are_two() -> None:
    recipe = quote(block(fixed_definition()))
    alias = (
        f"(recipe:0.0:{recipe}, a:0.0:{CORRECTIVE_MEMBER_ROUTE}()!'$recipe', "
        f"b:0.0:{CORRECTIVE_ROLE_ROUTE}()!'$recipe')!'done'"
    )
    assert len(inspect_router_declarations(alias, chat=False)) == 1

    copies = (
        f"(a:0.0:{CORRECTIVE_MEMBER_ROUTE}()!{recipe}, "
        f"b:0.0:{CORRECTIVE_ROLE_ROUTE}()!{recipe})!'done'"
    )
    with pytest.raises(RunnerRequestError) as caught:
        inspect_router_declarations(copies, chat=False)
    assert caught.value.code == DEFINITION_INVALID


def test_variant_empty_iteration_and_raw_dollar_closure_fail_closed() -> None:
    admit = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=()!"
    variant_body = f"(x=/probe()!'$input', {admit}'$input', {admit}'fixed')!'done'"
    variant = (
        f"(recipe={quote(variant_body.replace('$', '$$'))}, {CANDIDATE_ROUTE}()!'$recipe')!'done'"
    )
    duplicate = f"(xs='[]', $xs*(({admit}'{{}}', {admit}'{{}}')!'done')!'$1')!'outer'"
    nested = f"(recipe={quote((admit + quote('$$missing')).replace('$', '$$'))}, "
    nested += f"{CANDIDATE_ROUTE}()!'$recipe')!'done'"
    invalid = (variant, duplicate, admit + quote("$missing"), admit + quote("$$missing"), nested)

    for expression in invalid:
        with pytest.raises(RunnerRequestError) as caught:
            inspect_router_declarations(expression, chat=False)
        assert caught.value.code == DEFINITION_INVALID

    empty = f"(value:0.0:'', {admit}'$value')!'done'"
    with pytest.raises(RunnerRequestError):
        inspect_router_declarations(empty, chat=False)
    escaped = inspect_router_declarations(admit + quote('{"literal":"\\u0024"}'), chat=False)
    assert escaped["router_1"].exact_intent == b'{"literal":"\\u0024"}'


async def _settle_fake_drive(runner: Url4Executor, outcome: str) -> None:
    if outcome == "normal":
        frames = [x async for x in runner.execute("ignored")]
        assert any(isinstance(x, Completed) for x in frames)
        return
    failure = ValueError if outcome == "error" else asyncio.CancelledError
    with pytest.raises(failure):
        async for _ in runner.execute("ignored"):
            pass


@pytest.mark.parametrize(
    ("shape", "outcome"),
    [
        ("expression", "normal"),
        ("expression", "error"),
        ("expression", "cancel"),
        ("chat", "normal"),
    ],
)
@pytest.mark.asyncio
async def test_drive_binds_one_manifest_and_revokes_late_children_on_every_exit(
    monkeypatch: pytest.MonkeyPatch, shape: str, outcome: str
) -> None:
    declarations = inspect_router_declarations(block(fixed_definition()), chat=False)
    scanned: list[bool] = []
    monkeypatch.setattr(
        gateway_endpoints,
        "inspect_router_declarations",
        lambda _text, *, chat: scanned.append(chat) or declarations,
    )
    release = asyncio.Event()
    late: list[asyncio.Task[None]] = []
    observed: list[object] = []

    async def evaluate(*_args: object) -> object:
        observed.append(current_manifest())

        async def child() -> None:
            await release.wait()
            observed.append(current_manifest())

        late.append(asyncio.create_task(child()))
        if outcome == "error":
            raise ValueError("evaluation failed")
        if outcome == "cancel":
            raise asyncio.CancelledError
        return SimpleNamespace(body="ok", media_type=None)

    runner = Url4Executor(io=StaticIOLayer({}), run_shape=cast(RunShape, shape))
    monkeypatch.setattr(runner, "_evaluate_in_copy", evaluate)
    await _settle_fake_drive(runner, outcome)
    release.set()
    await late[0]

    assert scanned == [shape == "chat"]
    assert observed[0] is declarations.manifest
    assert observed[1:] == [None]
    assert current_manifest() is None


def test_tools_rewrite_preserves_router_site_intent_and_count() -> None:
    admit = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=()!'{{}}'"
    recipe = f"(router_1_admit:0.0:{admit}, model_1:0.0:/prov/m($router_1_admit)!'hi')!'$model_1'"
    before = inspect_router_declarations(recipe, chat=True)
    after = inspect_router_declarations(tools_expression(recipe), chat=True)
    assert tuple(after.by_binding) == tuple(before.by_binding) == ("router_1",)
    assert after["router_1"].exact_intent == before["router_1"].exact_intent


@pytest.mark.asyncio
async def test_direct_skips_scan_and_cannot_dispatch_a_router_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = router_gateway()
    async with world(gateway) as node:
        inspected = Mock(side_effect=AssertionError("direct run scanned"))
        monkeypatch.setattr(gateway_endpoints, "inspect_router_declarations", inspected)
        runner = Url4Executor(io=node, run_shape="direct")
        with pytest.raises(ResolutionError) as caught:
            async for _ in runner.execute(f"{ROUTER_ADMIT_ROUTE}?binding=router_1"):
                pass
    assert caught.value.code == ErrorCode.ENDPOINT_NOT_FOUND
    inspected.assert_not_called()
    assert gateway.calls() == []


@pytest.mark.asyncio
async def test_malformed_root_and_nested_malformed_keep_runtime_ownership() -> None:
    runner = Url4Executor(io=StaticIOLayer({}))
    with pytest.raises(ParseError) as caught:
        async for _ in runner.execute("("):
            pass
    assert caught.value.code == ErrorCode.MALFORMED_SOURCE
    summary = runner.last_summary()
    assert summary is not None and summary.error_code == ErrorCode.MALFORMED_SOURCE

    admit = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=()!'{{}}'"
    expression = f"(bad:0.0:{CANDIDATE_ROUTE}()!'(', good:0.0:{admit})!'done'"
    assert tuple(inspect_router_declarations(expression, chat=False).by_binding) == ("router_1",)


def test_membership_precedes_first_run_input_codec_files_gateway_and_publication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intent = spec_text(fixed_definition())
    declarations = freeze_declarations(
        (
            CallObservation(
                (("dep", "admit"),),
                ROUTER_ADMIT_ROUTE,
                (("binding", "router_1"),),
                intent,
                intent,
                False,
                "local_expression",
                False,
            ),
        )
    )
    first = Mock(side_effect=AssertionError("first_run reached"))
    monkeypatch.setattr(router_admit, "first_run", first)
    files = AsyncMock(side_effect=AssertionError("files reached"))
    gateway = router_gateway()

    with bind_declarations(declarations), pytest.raises(RunnerRequestError):
        admit_step(gateway, intent + " ", files=files)
    first.assert_not_called()
    files.assert_not_awaited()
    assert gateway.calls() == []


@pytest.mark.asyncio
async def test_c13_port_propagates_admit_membership_instead_of_projecting_join_failure() -> None:
    refused = AsyncMock(
        side_effect=RunnerRequestError("not a member", code=DEFINITION_INVALID, permanent=True)
    )
    with pytest.raises(ResolutionError) as converted:
        await gateway_endpoints._converted(ROUTER_ADMIT_ROUTE, refused)(cast(Request, None))
    node = cast(Url4Node, SimpleNamespace(evaluate=AsyncMock(side_effect=converted.value)))

    with pytest.raises(ResolutionError) as propagated:
        await gateway_endpoints._evaluate_port(node)("block", {})
    assert propagated.value is converted.value


@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.asyncio
async def test_runtime_v1_router_requires_an_independently_static_exact_member(
    declared: bool,
) -> None:
    intent = spec_text(fixed_definition())
    admit = (
        f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=({{input: {quote(QUESTION)}}})!{quote(intent)}"
    )
    static = f"xs:0.0:'[]', declaration:0.0:$xs*({admit})!'$1', " if declared else ""
    expression = f"({static}text:0.0:{quote(admit)}, runtime:0.0:/v1($text)!'$1')!'$runtime'"
    assert len(inspect_router_declarations(expression, chat=False)) == int(declared)
    gateway = router_gateway()
    failure: ResolutionError | None = None

    async with world(gateway) as node:
        runner = Url4Executor(io=node)
        with request_scope(SCOPE), capture_operation_calls():
            if declared:
                frames = [frame async for frame in runner.execute(expression)]
            else:
                frames = []
                with pytest.raises(ResolutionError) as caught:
                    async for frame in runner.execute(expression):
                        frames.append(frame)
                failure = caught.value

    if declared:
        assert any(isinstance(frame, Completed) for frame in frames)
        assert gateway.calls()
    else:
        assert failure is not None and failure.code == DEFINITION_INVALID
        assert not any(isinstance(frame, Completed) for frame in frames)
        assert gateway.calls() == []

"""A run's prepared Router rows reach its Candidate result once, through the real result callers.

FEATURE: Router Recipe extension, C15 prepared definition snapshot. STORY: as the Engine finishing
the result of a run that froze a prepared Router, I attach that Router's `D` as
`router_definitions`, so the stored result rebuilds without the input source.
INVARIANT: only the live root run's prepared declarations become rows, sorted by binding, read
once when the result builder is made; an inline declaration never does; a nested Candidate's
result carries none; a child that outlives the lease refuses with its own RuntimeError (never a
silent v1, never `benchmark_unavailable`); a run with no prepared Router keeps today's v1 bytes.
WHY the real faces: `finalize_candidate_result` (held), `aggregate_result` (the sync face on its
copied-context thread) and `aggregate_body_async` (parked) are the result callers; none of them
passes rows, so each must read the lease the same way.
WHY a prepared declaration is built by hand: no C14 source exists yet, so nothing in the run
freezes one; the bridge is dormant until then.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from test_candidate_result_contract import _scored_case
from test_failed_router_operations_carrier import _attempt, _case
from test_router_result_reader import DEFINITIONS, FAILED_CLASSIFY, SELECTED, _join
from test_shared_grading_aggregation import _envelope, _grading, _Hook, _path, _selected, mean_score

from screamingface_engine.artifacts.spool import ResultSpool, binding_result_spool
from screamingface_engine.benchmarks import failed_router_operations
from screamingface_engine.benchmarks.aggregation import CandidateScore, SelectedCase
from screamingface_engine.benchmarks.case_result_store import CaseResultStore, binding_case_results
from screamingface_engine.benchmarks.contract import (
    CANDIDATE_RESULT_SCHEMA,
    CANDIDATE_RESULT_SCHEMA_V2,
    CANDIDATE_ROUTE,
    CaseResult,
    OperationOutput,
)
from screamingface_engine.benchmarks.grading_endpoints import (
    async_aggregate_endpoint,
    deliver_result,
    deliver_result_sync,
)
from screamingface_engine.benchmarks.result_body import encode_result_body
from screamingface_engine.benchmarks.result_builder import CandidateResultBuilder
from screamingface_engine.candidate_scope import in_candidate_invocation
from screamingface_engine.router_definition import canonical
from screamingface_engine.router_definition_lease import RevokedDeclarationLeaseError, current_lease
from screamingface_engine.world.candidate_adapter import install_candidate_invocation
from screamingface_engine.world.router_definition_set import (
    Declaration,
    DefinitionSet,
    bind_declarations,
)
from url4 import RelExpr, render, text
from url4.peer.server import Request, Url4Node

RAW = json.dumps([_envelope(1, _grading(1)), _envelope(2, _grading(2))])
_MATCHED = SELECTED.replace(json.loads(SELECTED)["revision"], DEFINITIONS["v1"]["revision"])


def _declaration(binding: str, version: str, *, prepared: bool = True) -> Declaration:
    definition = DEFINITIONS[version]["definition"]
    # WHY any exact intent: the C2 carrier of a prepared ref is C14's; rows never read the intent.
    intent = json.dumps({"definition": definition}).encode()
    revision = DEFINITIONS[version]["revision"]
    return Declaration(binding, intent, canonical(definition), revision, prepared=prepared)


def _set(*declarations: Declaration) -> DefinitionSet:
    manifest = tuple(
        sorted((d.binding, revision) for d in declarations if (revision := d.revision) is not None)
    )
    return DefinitionSet(MappingProxyType({d.binding: d for d in declarations}), manifest)


def _row(binding: str, version: str) -> dict[str, Any]:
    return {"binding": binding, **DEFINITIONS[version]}


def _kwargs() -> dict[str, Any]:
    return dict(
        benchmark_id="test-benchmark",
        benchmark_revision="rev",
        selected_cases=_selected(1, 2),
        grading_material=lambda case_id: (5, -3),
        scorer=mean_score,
    )


async def _held_text() -> str:
    return await deliver_result(await _path(_Hook()).aggregate_result_async(RAW, **_kwargs()))


def _sync_text() -> str:
    return deliver_result_sync(_path(_Hook()).aggregate_result(RAW, **_kwargs()))


async def _parked_texts(store: CaseResultStore | None) -> list[str]:
    """The parked body written whole, and streamed through a run spool on its worker thread."""

    with binding_case_results(store):
        body = await _path(_Hook()).aggregate_body_async(RAW, **_kwargs())
        spool = ResultSpool(None, inline_cap=1_000_000, hard_cap=1_000_000)
        with binding_result_spool(spool):
            streamed = await deliver_result(body)
        return [encode_result_body(body), streamed]


async def _unleased(make: Callable[[], Any]) -> Any:
    return await asyncio.create_task(make(), context=contextvars.Context())


def _model() -> OperationOutput:
    fields = {"operation_id": "op_model_1", "output": "{}", "finish_reason": "stop"}
    return OperationOutput.model_validate({**fields, "accounting": None})


def _builder(case: CaseResult, *, parked: bool, **options: Any) -> CandidateResultBuilder:
    builder = CandidateResultBuilder(
        benchmark_id="ifeval",
        benchmark_revision="rev",
        selected_cases=[
            SelectedCase(case_id=case.case_id, input=case.input, metadata=case.metadata)
        ],
        scorer=lambda _cases: CandidateScore(score=1.0, metrics={"pass_rate": 1.0}),
        failure_policy="coverage_declare",
        parked=parked,
        **options,
    )
    builder.add(case)
    return builder


def _text(builder: CandidateResultBuilder, *, parked: bool) -> str:
    if parked:
        return encode_result_body(builder.finish_body())
    return deliver_result_sync(builder.finish_result())


# --- the live root run ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_live_root_run_attaches_only_its_prepared_rows_sorted_by_binding() -> None:
    declared = _set(
        _declaration("router_7", "v1"),
        _declaration("router_2", "v3", prepared=False),
        _declaration("router_10", "v2"),
    )

    with bind_declarations(declared, terminal=True):
        stored = json.loads(await _held_text())

    assert stored["schema"] == CANDIDATE_RESULT_SCHEMA_V2
    # WHY router_10 first: one ascending string order (C15); the inline router_2 has no row.
    assert stored["router_definitions"] == [_row("router_10", "v2"), _row("router_7", "v1")]


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [True, False], ids=["store", "no-store"])
async def test_held_sync_and_parked_faces_write_one_v2_byte_string(
    tmp_path: Path, bound: bool
) -> None:
    store = CaseResultStore.create(tmp_path) if bound else None
    try:
        with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
            held = await _held_text()
            synced = await asyncio.to_thread(contextvars.copy_context().run, _sync_text)
            parked = await _parked_texts(store)
    finally:
        if store is not None:
            store.close()

    assert [synced, *parked] == [held] * 3
    stored = json.loads(held)
    assert stored["schema"] == CANDIDATE_RESULT_SCHEMA_V2
    assert stored["router_definitions"] == [_row("router_7", "v1")]


@pytest.mark.asyncio
@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
async def test_rows_are_read_when_the_builder_is_made_so_its_finish_never_reads_the_lease(
    parked: bool,
) -> None:
    case = _scored_case(operations=[_model(), _join(_MATCHED)])

    with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
        builder = _builder(case, parked=parked)
        inside = _text(_builder(case, parked=parked), parked=parked)
    after = _text(builder, parked=parked)

    assert after == inside
    assert json.loads(after)["router_definitions"] == [_row("router_7", "v1")]


# --- no prepared Router: today's bytes ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "declared",
    [
        pytest.param(_set(), id="empty-lease"),
        pytest.param(_set(_declaration("router_7", "v1", prepared=False)), id="inline-only"),
    ],
)
async def test_a_run_with_no_prepared_router_keeps_the_unleased_v1_bytes(
    declared: DefinitionSet,
) -> None:
    unleased = [await _unleased(_held_text), *await _unleased(lambda: _parked_texts(None))]

    with bind_declarations(declared, terminal=True):
        leased = [await _held_text(), *await _parked_texts(None)]

    assert leased == unleased
    assert json.loads(unleased[0])["schema"] == CANDIDATE_RESULT_SCHEMA
    assert "router_definitions" not in json.loads(unleased[0])


@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
def test_explicit_rows_keep_their_meaning_inside_a_prepared_lease(parked: bool) -> None:
    case = _scored_case(operations=[_model()])
    explicit = [_row("router_9", "v2")]

    def made(rows: list[dict[str, Any]]) -> dict[str, Any]:
        builder = _builder(case, parked=parked, router_definitions=rows)
        return json.loads(_text(builder, parked=parked))

    with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
        assert made(explicit)["router_definitions"] == explicit
        assert made([])["schema"] == CANDIDATE_RESULT_SCHEMA


# --- revision safeguards ------------------------------------------------------------------------


@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
def test_a_record_that_names_another_revision_than_its_leased_row_is_refused(
    parked: bool,
) -> None:
    case = _scored_case(operations=[_model(), _join(SELECTED)])

    with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
        builder = _builder(case, parked=parked)
        with pytest.raises(ValueError, match="names its binding's row revision"):
            _text(builder, parked=parked)


@pytest.mark.parametrize(
    ("declared", "rule"),
    [
        pytest.param(
            _set(
                Declaration(
                    "router_7",
                    b"{}",
                    canonical(DEFINITIONS["v1"]["definition"]),
                    DEFINITIONS["v2"]["revision"],
                    prepared=True,
                )
            ),
            "revision does not recompute",
            id="wrong-revision",
        ),
        pytest.param(
            DefinitionSet(
                MappingProxyType(
                    {
                        "router_7": _declaration("router_7", "v1"),
                        "router_8": _declaration("router_7", "v1"),
                    }
                ),
                (),
            ),
            "each binding once",
            id="duplicate-binding",
        ),
        pytest.param(
            _set(Declaration("router_7", b"{}", None, None, prepared=True)),
            r"router_definitions\[0\] is invalid",
            id="no-frozen-definition",
        ),
    ],
)
@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
def test_a_leased_row_the_stored_result_would_refuse_is_refused_when_the_builder_is_made(
    declared: DefinitionSet, rule: str, parked: bool
) -> None:
    case = _scored_case(operations=[_model()])

    with bind_declarations(declared, terminal=True), pytest.raises(ValueError, match=rule):
        _builder(case, parked=parked)


# --- the lease and caller boundary --------------------------------------------------------------


def _request() -> Request:
    return Request(path="/aggregate", context=RAW, intent="aggregate:2", params={})


@pytest.mark.asyncio
@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
async def test_a_late_child_refuses_with_its_own_error_and_never_writes_v1(parked: bool) -> None:
    release = asyncio.Event()
    face = _path(_Hook())

    async def aggregate(rows: str, case_ids: tuple[int, ...]) -> Any:
        await release.wait()
        run = face.aggregate_body_async if parked else face.aggregate_result_async
        return await run(rows, **{**_kwargs(), "selected_cases": _selected(*case_ids)})

    endpoint = async_aggregate_endpoint(label="Late", available_case_count=2, aggregate=aggregate)
    with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
        # WHY a task: its copied context keeps the lease cell after the root's lease ends.
        late = asyncio.ensure_future(endpoint(_request()))
    release.set()

    with pytest.raises(RevokedDeclarationLeaseError) as refused:
        await late
    # WHY: the endpoint maps OSError and ValueError to benchmark_unavailable.
    assert isinstance(refused.value, RuntimeError)
    assert not isinstance(refused.value, ValueError | OSError)


@pytest.mark.asyncio
async def test_a_nested_candidate_result_carries_no_outer_rows_and_the_root_keeps_them() -> None:
    unleased = await _unleased(_held_text)
    seen: dict[str, Any] = {}
    node = Url4Node("prepared-rows")

    async def probe(request: Request) -> str:
        seen["nested"] = in_candidate_invocation()
        seen["text"] = await _held_text()
        return "answer"

    node.endpoint("/probe")(probe)
    install_candidate_invocation(node)
    candidate = RelExpr(
        path=CANDIDATE_ROUTE,
        context="question",
        intent=text("/probe('x')!'go'"),
        params=(("web_search", "false"),),
    )
    try:
        with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
            await node.evaluate(render(candidate))
            root = await _held_text()
    finally:
        await node.aclose()

    assert seen["nested"] is True
    assert seen["text"] == unleased
    assert json.loads(root)["router_definitions"] == [_row("router_7", "v1")]


def _late_endpoint(
    *, parked: bool, release: asyncio.Event, seen: dict[str, bool]
) -> Callable[[Request], Awaitable[str]]:
    """An aggregate endpoint that waits for ``release``, then notes what its task inherited."""

    face = _path(_Hook())

    async def aggregate(rows: str, case_ids: tuple[int, ...]) -> Any:
        await release.wait()
        lease = current_lease()
        seen["nested"] = in_candidate_invocation()
        seen["revoked"] = lease is not None and lease.revoked
        run = face.aggregate_body_async if parked else face.aggregate_result_async
        return await run(rows, **{**_kwargs(), "selected_cases": _selected(*case_ids)})

    return async_aggregate_endpoint(label="Late", available_case_count=2, aggregate=aggregate)


@pytest.mark.asyncio
@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
async def test_a_late_child_inside_a_nested_candidate_refuses_like_a_root_late_child(
    parked: bool,
) -> None:
    """INVARIANT: an ended lease refuses before the nested filter can return no rows (C9 lease)."""

    release = asyncio.Event()
    seen: dict[str, bool] = {}
    endpoint = _late_endpoint(parked=parked, release=release, seen=seen)
    late: list[asyncio.Future[str]] = []
    node = Url4Node("late-nested")

    async def probe(request: Request) -> str:
        # WHY a task: it keeps both the nesting flag and the lease cell after the lease ends.
        late.append(asyncio.ensure_future(endpoint(_request())))
        return "answer"

    node.endpoint("/probe")(probe)
    install_candidate_invocation(node)
    candidate = RelExpr(
        path=CANDIDATE_ROUTE,
        context="question",
        intent=text("/probe('x')!'go'"),
        params=(("web_search", "false"),),
    )
    try:
        with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
            await node.evaluate(render(candidate))
        release.set()
        with pytest.raises(RevokedDeclarationLeaseError):
            await late[0]
    finally:
        await node.aclose()

    assert seen == {"nested": True, "revoked": True}


# --- a Router-failed Case (C11 carrier) under a live prepared lease ---------------------------


@pytest.mark.parametrize("matching", [True, False], ids=["matching", "wrong-revision"])
def test_a_router_failed_attempt_keeps_its_record_under_a_lease(matching: bool) -> None:
    """INVARIANT (C11, C15): each failed Attempt keeps its record; a wrong revision refuses."""

    old = json.loads(FAILED_CLASSIFY)["revision"]
    record = FAILED_CLASSIFY.replace(old, DEFINITIONS["v1"]["revision"] if matching else old)
    carrier = {("7", n): [_join(record)] for n in (1, 2)}

    def made(parked: bool) -> str:
        case = _case(attempts=[_attempt(1), _attempt(2)])
        with failed_router_operations.binding_failed_router_operations(carrier):
            return _text(_builder(case, parked=parked), parked=parked)

    with bind_declarations(_set(_declaration("router_7", "v1")), terminal=True):
        if not matching:
            for parked in (False, True):
                with pytest.raises(ValueError, match="names its binding's row revision"):
                    made(parked)
            return
        held, parked = made(False), made(True)

    assert held == parked
    stored = json.loads(held)
    assert stored["router_definitions"] == [_row("router_7", "v1")]
    [case] = stored["cases"]
    assert case.get("operations") is None  # WHY: under Attempts, each Attempt carries its own
    kept = [OperationOutput.model_validate(op) for a in case["attempts"] for op in a["operations"]]
    assert [op.router.document() for op in kept if op.router] == [json.loads(record)] * 2

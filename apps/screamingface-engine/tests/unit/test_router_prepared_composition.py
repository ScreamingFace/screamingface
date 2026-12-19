"""The prepared-input authority as composed, and the rows its frozen set leaves on every result.

FEATURE: Router Recipe extension, Unit 6 prepared inputs (C2, C14, C15). The composition root
passes one run's authority to its executor; the set the run freezes through that authority is the
set the Candidate result faces read, so its rows equal those of a hand-built prepared set.
STORY: as an Engine operator, a composed run serves a prepared root only when given an authority;
as the Engine finishing a result, a set frozen from the source writes the same bytes as before.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from contextlib import AsyncExitStack
from pathlib import Path

import pytest
from router_support import router_gateway
from routing_support import world_config
from test_failed_router_operations_carrier import _attempt, _case
from test_router_input_authority import _Authority
from test_router_prepared_executor import _DEFINITION_REF, _body, _prepared, _stored
from test_router_prepared_freeze import _inline_intent, _ref_intent, _scanned
from test_router_prepared_result_binding import (
    _builder,
    _declaration,
    _held_text,
    _parked_texts,
    _set,
    _sync_text,
    _text,
)
from test_router_prepared_run import _Opener
from test_router_result_reader import DEFINITIONS, FAILED_CLASSIFY, _join

from screamingface_engine.benchmarks import failed_router_operations
from screamingface_engine.benchmarks.case_result_store import CaseResultStore
from screamingface_engine.router_definition_lease import DefinitionSet
from screamingface_engine.runner.main import build_executor
from screamingface_engine.world.router_definition_set import bind_declarations
from screamingface_engine.world.router_prepared_run import open_prepared_inputs
from url4.core.errors import ResolutionError
from url4.streaming.interfaces import Completed

# --- the composition root ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("served", [True, False], ids=["authority", "no-authority"])
async def test_the_composed_executor_serves_a_prepared_root_only_with_an_authority(
    served: bool,
) -> None:
    gateway, opener = router_gateway(), _Opener(_stored())
    frames, error = [], None
    async with gateway.client() as client:
        executor = build_executor(
            {}, world_config(), client=client, prepared_inputs=opener if served else None
        )
        try:
            frames = [frame async for frame in executor.execute(_prepared(_body(_DEFINITION_REF)))]
        except ResolutionError as exc:
            error = exc

    if not served:
        assert isinstance(error, ResolutionError) and error.code == "endpoint_not_found"
        assert (frames, opener.entered, gateway.calls()) == ([], 0, [])
        return
    completed = frames[-1]
    assert isinstance(completed, Completed) and completed.result.body is not None
    assert json.loads(completed.result.body)["status"] == "answered"
    assert [[ref.kind for ref in refs] for refs in opener.authority.authorized] == [
        ["definition"],
        ["question"],
    ]
    assert (opener.entered, opener.exited) == (1, 1)


# --- C15: the source's frozen set is the hand-built prepared set ------------------------------


async def _frozen_from_source() -> DefinitionSet:
    """router_7 (v1) and router_10 (v2) prepared through the authority; router_2 (v3) inline."""
    authority = _Authority()
    for version in ("v1", "v2"):
        authority.put(DEFINITIONS[version]["definition"])
    scanned = _scanned(
        ("router_7", _ref_intent(DEFINITIONS["v1"]["definition"], "router_7")),
        ("router_2", _inline_intent(DEFINITIONS["v3"]["definition"], "router_2")),
        ("router_10", _ref_intent(DEFINITIONS["v2"]["definition"], "router_10")),
    )
    async with AsyncExitStack() as stack:
        frozen, question = await open_prepared_inputs(stack, _Opener(authority), scanned, None)
    assert frozen is not None and question is None
    return frozen


def _hand_built() -> DefinitionSet:
    return _set(
        _declaration("router_7", "v1"),
        _declaration("router_2", "v3", prepared=False),
        _declaration("router_10", "v2"),
    )


async def _faces(declared: DefinitionSet, store: CaseResultStore) -> list[str]:
    with bind_declarations(declared, terminal=True):
        held = await _held_text()
        synced = await asyncio.to_thread(contextvars.copy_context().run, _sync_text)
        return [held, synced, *await _parked_texts(store)]


@pytest.mark.asyncio
async def test_a_set_frozen_from_the_source_writes_the_hand_built_rows_on_every_face(
    tmp_path: Path,
) -> None:
    frozen, hand = await _frozen_from_source(), _hand_built()
    assert frozen.prepared_rows() == hand.prepared_rows()
    assert [row["binding"] for row in frozen.prepared_rows()] == ["router_10", "router_7"]

    roots = [tmp_path / name for name in ("frozen", "hand")]
    for root in roots:
        root.mkdir()
    stores = [CaseResultStore.create(root) for root in roots]
    try:
        from_source = await _faces(frozen, stores[0])
        from_hand = await _faces(hand, stores[1])
    finally:
        for store in stores:
            store.close()

    # INVARIANT (C15, #2414): held, sync and both parked faces write one byte string either way.
    assert from_source == from_hand == [from_hand[0]] * 4


def test_a_router_failed_attempt_keeps_its_record_under_a_set_frozen_from_the_source() -> None:
    """INVARIANT (C11, C15): each failed Attempt keeps its record under the source's set too."""
    old = json.loads(FAILED_CLASSIFY)["revision"]
    record = FAILED_CLASSIFY.replace(old, DEFINITIONS["v1"]["revision"])
    carrier = {("7", n): [_join(record)] for n in (1, 2)}
    frozen = asyncio.run(_frozen_from_source())

    def made(declared: DefinitionSet, parked: bool) -> str:
        case = _case(attempts=[_attempt(1), _attempt(2)])
        with (
            failed_router_operations.binding_failed_router_operations(carrier),
            bind_declarations(declared, terminal=True),
        ):
            return _text(_builder(case, parked=parked), parked=parked)

    sets = (frozen, _hand_built())
    texts = [made(declared, parked) for declared in sets for parked in (False, True)]
    assert texts == [texts[0]] * 4
    assert json.loads(texts[0])["router_definitions"][1]["binding"] == "router_7"

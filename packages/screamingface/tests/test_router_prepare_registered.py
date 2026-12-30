"""A Router bound to a prepared definition evaluates by reference; a prepared question never does.

FEATURE: Unit 6 prepared Router inputs, registered evaluation (C12, C14).
STORY: as a benchmark author, I evaluate a Router bound to its stored definition: the registered
Candidate carries the reference to it, the Engine must advertise ``router-input-ref-v1``, and a
definition that no longer matches what I prepared is refused before anything is spent.
INVARIANT (order): benchmark, then the operator catalog for a Vote, then the compile with
its revision check, then capabilities, then the Model listing, then registration.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from _prepared_input_fixtures import (
    INPUT_REF_ID,
    MODES,
    OPERATORS,
    Inputs,
    operator_catalog,
    prepare,
    prompted_router,
    quiet_retries,
)
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    ENGINE_URL,
    ROUTER_ID,
    Engine,
    Port,
    Reached,
    _summary,
    document,
    router,
)
from _run_transport import AsyncPlaying
from test_router_subset_vote_metadata import vote_router
from url4 import Expression, Source, Text, build

import screamingface as sf
from screamingface._evaluation.model import Candidate, _Evaluation
from screamingface._evaluation.router_compile import admit_envelope
from screamingface._evaluation.router_definitions import definition_digest
from screamingface._evaluation.router_stored import with_reference_carriers
from screamingface._surface.prepared import mint_definition


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


class Recording(Port):
    """The run port that keeps the Candidates it was asked to register."""

    def __init__(self, log: list[str]) -> None:
        super().__init__(log)
        self.candidates: tuple[Candidate, ...] = ()

    def register_run(
        self,
        evaluation: _Evaluation | None,
        candidates: tuple[Candidate, ...],
        *,
        detach: bool = False,
        deadline_s: int | None = None,
        source_auth: str | None = None,
    ) -> str:
        self.candidates = candidates
        return super().register_run(
            evaluation, candidates, detach=detach, deadline_s=deadline_s, source_auth=source_auth
        )


class VoteEngine(Engine):
    """The evaluation Engine with an operator catalog and every route ``routes`` names served."""

    def __init__(self, catalog: httpx.Response, routes: list[str], *answers: httpx.Response):
        super().__init__(*answers)
        self.catalog = catalog
        self.routes = routes

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/operators":
            self.log.append(OPERATORS)
            return self.catalog
        if request.url.path == "/v1/models":
            self.log.append("GET /v1/models")
            body = {"object": "list", "data": [_summary(route) for route in self.routes]}
            return httpx.Response(200, json=body)
        return super().__call__(request)


def prepared(value: sf.Router, *catalog: httpx.Response) -> sf.PreparedRouterDefinition:
    """``value``'s definition, prepared through a Client on its own Engine."""

    stored = prepare(Inputs(operators=catalog), "sync", "prepare_router_definition", value)
    assert isinstance(stored, sf.PreparedRouterDefinition), stored
    return stored


def evaluated(engine: Engine, candidates: Any, mode: str) -> tuple[object, Recording]:
    """What one evaluation raised (``Reached`` at registration), and the port it reached."""

    port = Recording(engine.log)
    transport = httpx.MockTransport(engine)

    async def run_async() -> object:
        async with sf.AsyncClient(
            engine_url=ENGINE_URL, http_transport=transport, run_transport=AsyncPlaying(port)
        ) as session:
            return await session.evaluate(candidates, benchmark="fixture", progress=False)

    def run_sync() -> object:
        with sf.Client(engine_url=ENGINE_URL, http_transport=transport, run_transport=port) as s:
            return s.evaluate(candidates, benchmark="fixture", progress=False)

    call: Callable[[], object] = (lambda: asyncio.run(run_async())) if mode == "async" else run_sync
    try:
        return call(), port
    except (Reached, sf.ScreamingFaceError, TypeError) as raised:
        return raised, port


def routes_of(value: sf.Router) -> list[str]:
    classifier: Any = value.classifier
    routes = [classifier.model.model, *(model.model for _, model, _ in value.candidates)]
    return list(dict.fromkeys(routes))


def candidate_text(linked: str) -> str:
    """The compiled Candidate url4 a linked evaluation url4 binds as ``$candidate``."""

    root = build(linked)
    assert isinstance(root, Expression)
    (value,) = [s.value for s in root.sources if isinstance(s, Source) and s.name == "candidate"]
    assert isinstance(value, Text)
    return value.value


@MODES
def test_a_bound_router_registers_the_reference_carrier_of_its_compiled_definition(
    mode: str,
) -> None:
    authored = router()
    inline = Engine(document(ROUTER_ID))
    by_reference = Engine(document(ROUTER_ID, INPUT_REF_ID))

    _, unbound = evaluated(inline, authored, mode)
    outcome, bound = evaluated(
        by_reference, authored.with_prepared_definition(prepared(authored)), mode
    )

    assert isinstance(outcome, Reached), outcome
    assert by_reference.log[:2] == [BENCHMARK, CAPABILITIES]
    assert by_reference.log[-1] == "register"
    (registered,) = bound.candidates
    (inline_candidate,) = unbound.candidates
    # INVARIANT: the very bytes the stored-Recipe reader re-derives from the inline compile.
    inline_text = candidate_text(inline_candidate.url4)
    assert candidate_text(registered.url4) == with_reference_carriers(inline_text)
    assert candidate_text(registered.url4) != inline_text


@MODES
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((ROUTER_ID,), [INPUT_REF_ID]), ((), [INPUT_REF_ID, ROUTER_ID])],
    ids=["no-input-ref", "none"],
)
def test_a_bound_router_needs_router_input_ref_before_the_model_listing(
    mode: str, advertised: tuple[str, ...], missing: list[str]
) -> None:
    authored = router()
    engine = Engine(document(*advertised))

    outcome, port = evaluated(engine, authored.with_prepared_definition(prepared(authored)), mode)

    assert isinstance(outcome, sf.EngineCapabilityError), outcome
    assert isinstance(outcome.details, dict)
    assert outcome.details["missing"] == missing
    assert engine.log == [BENCHMARK, CAPABILITIES]
    assert port.candidates == ()


@MODES
def test_an_unbound_router_still_needs_router_v1_alone(mode: str) -> None:
    engine = Engine(document(ROUTER_ID))

    outcome, _ = evaluated(engine, router(), mode)

    assert isinstance(outcome, Reached), outcome


@MODES
def test_a_bound_vote_router_checks_its_revision_then_registers_by_reference(mode: str) -> None:
    authored = vote_router()
    bound = authored.with_prepared_definition(prepared(authored, operator_catalog()))
    ready = document(ROUTER_ID, INPUT_REF_ID, "router-placement-v1")
    engine = VoteEngine(operator_catalog(), routes_of(authored), ready)

    outcome, port = evaluated(engine, bound, mode)

    assert isinstance(outcome, Reached), outcome
    assert engine.log[:3] == [BENCHMARK, OPERATORS, CAPABILITIES]
    (registered,) = port.candidates
    assert '"definition_ref"' in registered.url4


@MODES
def test_a_vote_definition_that_changed_since_preparing_is_refused_before_capabilities(
    mode: str,
) -> None:
    authored = vote_router()
    bound = authored.with_prepared_definition(prepared(authored, operator_catalog()))
    # The Engine now serves another version of the extract operator the Vote pins.
    newer = operator_catalog()
    body = newer.json()
    for row in body["data"]:
        if row["name"] == "last_line":
            row.update(id="last_line@2", version=2)
    engine = VoteEngine(
        httpx.Response(200, json=body, headers=dict(newer.headers)),
        routes_of(authored),
        document(ROUTER_ID, INPUT_REF_ID),
    )

    outcome, port = evaluated(engine, bound, mode)

    assert isinstance(outcome, sf.PlanningError), outcome
    assert (outcome.code, outcome.permanent, outcome.details) == (
        "invalid_request",
        True,
        {"field": "definition"},
    )
    assert engine.log == [BENCHMARK, OPERATORS]
    assert port.candidates == ()


@MODES
@pytest.mark.parametrize("many", [False, True], ids=["alone", "in-a-list"])
def test_a_prepared_question_is_never_an_evaluation_candidate(mode: str, many: bool) -> None:
    question = prepare(Inputs(), "sync", "prepare_router_question", "Which integral?")
    assert isinstance(question, sf.PreparedRouterQuestion)
    engine = Engine(document(ROUTER_ID, INPUT_REF_ID))

    outcome, port = evaluated(engine, [router(), question] if many else question, mode)

    assert isinstance(outcome, TypeError), outcome
    assert engine.log == []
    assert port.candidates == ()


@MODES
def test_a_bound_router_still_measures_its_inline_carrier_at_compile(mode: str) -> None:
    # WHY minted here: preparing refuses this Router (its ``R`` is over 64 KiB), so no receipt can
    # bind it; a value minted for its exact definition shows the compile still measures ``R``.
    oversized = prompted_router("a" * 40_000)
    envelope = admit_envelope(oversized, None)
    digest = definition_digest(envelope["definition"])
    ref = mint_definition(digest, 1, datetime(2026, 12, 20, tzinfo=UTC), envelope["revision"])
    engine = Engine(document(ROUTER_ID, INPUT_REF_ID))

    with pytest.raises(ValueError, match="larger than 64 KiB"):
        evaluated(engine, oversized.with_prepared_definition(ref), mode)

    assert engine.log == [BENCHMARK]

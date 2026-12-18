"""The run plan of a sf.SimilarityVote: its capability, its stored Candidate and its accounting.

FEATURE: OME-2183 similarity vote, unit 6 (similarity-compile), PRD rows ST-1, ST-3 (the
Evaluation path) and ST-20 (prd/similarity-vote-step.md, contracts C7, plan P5 and P9).
STORY: as a researcher, an Engine that cannot run the similarity call refuses my run before it
costs anything, and the embedding model never gets a chat probe.
INVARIANT defended: a Candidate with no similarity vote asks for no new capability and keeps its
stored bytes.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from _combine_flow_fixtures import flow_operators, flow_operators_response
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    MODELS,
    Engine,
    Port,
    Reached,
    async_client,
    client,
    document,
)
from _router_fixtures import protocol
from _run_transport import AsyncPlaying
from _similarity_fixtures import EMBEDDING_MODEL, step

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import SIMILARITY_VOTE, capabilities_for
from screamingface._evaluation.model import Candidate, _compiled_candidate, _Evaluation
from screamingface._results.codec import candidate_data, candidate_value
from screamingface.accounting import _ACCOUNTED_STAGES
from screamingface.errors import EngineCapabilityError

_PANEL = ["provider/general", "provider/code", "provider/selector"]
_OPERATORS = "GET /v1/operators"
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


def _similarity() -> sf.Recipe:
    return sf.Fanout(_PANEL) >> step()


def _vote() -> sf.Recipe:
    return sf.Fanout(_PANEL) >> sf.Vote()


class _Engine(Engine):
    """The capability Engine fake, which also serves the operator catalogue and records the model
    of each model-parameters probe."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        super().__init__(*answers)
        self.probed: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/operators":
            self.log.append(_OPERATORS)
            return flow_operators_response()
        if request.url.path == "/v1/model-parameters":
            self.probed.append(request.url.params["model"])
        return super().__call__(request)


class _Kept(Port):
    """The run port; it also keeps the Candidates it would register."""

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


def _submitted(engine: _Engine, submission: dict[str, Any], *, asynchronous: bool) -> object:
    if asynchronous:
        return asyncio.run(_submitted_async(engine, submission))
    with client(engine) as sync_client:
        try:
            return sync_client.evaluate(progress=False, **submission)
        except (Reached, sf.ScreamingFaceError) as exc:
            return exc


async def _submitted_async(engine: _Engine, submission: dict[str, Any]) -> object:
    async with async_client(engine) as aclient:
        try:
            return await aclient.evaluate(progress=False, **submission)
        except (Reached, sf.ScreamingFaceError) as exc:
            return exc


def _missing(refused: object) -> object:
    assert isinstance(refused, EngineCapabilityError), refused
    assert isinstance(refused.details, dict)
    return refused.details["missing"]


def _linked() -> str:
    return protocol(compile_candidate(_similarity(), operators=flow_operators()).url4)


# ---------------------------------------------------------------- ST-1, ST-20


def test_st1_the_plan_needs_the_similarity_capability() -> None:
    kinds = ("model", "similarity", "combine")

    assert SIMILARITY_VOTE == "similarity-vote-v1"
    assert capabilities_for(("fusion",), frozen_copy=False, operation_kinds=kinds) == {
        "similarity-vote-v1"
    }
    assert capabilities_for(("fusion",), frozen_copy=False, operation_kinds=("model",)) == set()
    assert capabilities_for(("fusion",), frozen_copy=False) == set()


def test_st20_capture_adds_no_frozen_copy_capability_for_similarity() -> None:
    assert capabilities_for(("fusion",), frozen_copy=True, operation_kinds=("similarity",)) == {
        "similarity-vote-v1"
    }


@_TWINS
@pytest.mark.parametrize("capture", [False, True], ids=["run", "capture"])
def test_st1_a_recipe_is_refused_before_registration_when_the_engine_lacks_the_id(
    asynchronous: bool, capture: bool
) -> None:
    engine = _Engine(document())
    submission = {"candidates": _similarity(), "benchmark": "fixture", "capture": capture}

    refused = _submitted(engine, submission, asynchronous=asynchronous)

    assert _missing(refused) == [SIMILARITY_VOTE]
    assert engine.log[0] == BENCHMARK
    assert engine.log[-1] == CAPABILITIES
    assert "register" not in engine.log


@_TWINS
def test_st1_a_linked_url4_is_refused_before_registration(asynchronous: bool) -> None:
    engine = _Engine(document())

    refused = _submitted(engine, {"candidates": _linked()}, asynchronous=asynchronous)

    assert _missing(refused) == [SIMILARITY_VOTE]
    assert engine.log == [CAPABILITIES]


@_TWINS
def test_st1_a_plain_vote_reads_no_capabilities(asynchronous: bool) -> None:
    engine = _Engine()

    reached = _submitted(
        engine, {"candidates": _vote(), "benchmark": "fixture"}, asynchronous=asynchronous
    )

    assert isinstance(reached, Reached)
    assert CAPABILITIES not in engine.log


def test_st3_the_registered_candidate_has_no_chat_probe_for_the_embedding_model() -> None:
    engine = _Engine(document(SIMILARITY_VOTE))
    port = _Kept(engine.log)
    options: dict[str, Any] = {
        "progress": False,
        "candidates": _similarity(),
        "benchmark": "fixture",
    }

    with sf.Client(
        engine_url="http://engine.test",
        http_transport=httpx.MockTransport(engine),
        run_transport=port,
    ) as sync_client:
        with pytest.raises(Reached):
            sync_client.evaluate(**options)

    (candidate,) = port.candidates
    assert engine.log[:2] == [BENCHMARK, _OPERATORS]
    assert MODELS in engine.log
    assert candidate.models == tuple(_PANEL)
    assert candidate.embedding_models == (EMBEDDING_MODEL,)
    assert EMBEDDING_MODEL not in engine.probed


def test_st3_the_async_port_keeps_the_same_candidate() -> None:
    engine = _Engine(document(SIMILARITY_VOTE))
    port = _Kept(engine.log)

    async def run() -> None:
        async with sf.AsyncClient(
            engine_url="http://engine.test",
            http_transport=httpx.MockTransport(engine),
            run_transport=AsyncPlaying(port),
        ) as aclient:
            with pytest.raises(Reached):
                await aclient.evaluate(
                    progress=False, candidates=_similarity(), benchmark="fixture"
                )

    asyncio.run(run())

    (candidate,) = port.candidates
    assert candidate.embedding_models == (EMBEDDING_MODEL,)
    assert EMBEDDING_MODEL not in engine.probed


# ---------------------------------------------------------------- P5, P9


def test_accounting_stage_of_similarity_is_synthesis() -> None:
    assert _ACCOUNTED_STAGES["similarity"] == "synthesis"


def _candidate(recipe: sf.Recipe) -> Candidate:
    compiled = compile_candidate(recipe, operators=flow_operators())
    return _compiled_candidate(
        name=recipe.name,
        kind=compiled.kind,
        models=compiled.models,
        url4=compiled.url4,
        operations=compiled.operations,
        members=compiled.members,
        embedding_models=compiled.embedding_models,
    )


def test_codec_writes_embedding_models_only_when_present() -> None:
    vote, similarity = _candidate(_vote()), _candidate(_similarity())

    assert "embedding_models" not in candidate_data(vote)
    assert vote.embedding_models == ()
    assert candidate_data(similarity)["embedding_models"] == [EMBEDDING_MODEL]
    assert candidate_value(candidate_data(similarity)).embedding_models == (EMBEDDING_MODEL,)
    assert candidate_value(candidate_data(vote)).embedding_models == ()
    assert list(candidate_data(vote)) == [
        "name",
        "kind",
        "models",
        "url4",
        "operations",
        "members",
        "answer_seed",
    ]


def test_the_candidate_repr_does_not_change() -> None:
    assert "embedding" not in repr(_candidate(_similarity()))

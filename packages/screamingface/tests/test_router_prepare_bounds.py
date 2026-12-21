"""Each prepared Router input is sized and checked before any request (C14, C16).

FEATURE: Unit 6 prepared Router inputs. ``prepare_router_definition`` stores ``D`` only when ``D``
and the envelope ``R`` that carries it each fit 64 KiB; ``prepare_router_question`` stores a
nonempty, unnormalized, strict UTF-8 question of at most 16,384 bytes. A Router with a Vote
synthesizer reads the operator catalog fresh, once, before its checks.
STORY: as a researcher, an input the Engine would refuse is refused on my machine, naming the
input, and nothing is sent; an input at its bound is stored.
INVARIANT: the bounds are independent and inclusive. ``$`` takes six bytes in ``R`` and one
in ``D``; ``é`` takes six in ``D`` (``\\u00e9``) and two in ``R``; so each bound is reached alone.
"""

from __future__ import annotations

from typing import Any

import pytest
from _prepared_input_fixtures import (
    MODES,
    OPERATORS,
    PUT_DEFINITION,
    PUT_QUESTION,
    Inputs,
    measured,
    operator_catalog,
    prepare,
    prompted_router,
    quiet_retries,
)
from _router_capability_fixtures import CAPABILITIES
from test_router_subset_vote_metadata import PINS, vote_router

import screamingface as sf
from screamingface._evaluation.router_definitions import canonical
from screamingface._evaluation.router_ir import definition
from screamingface._surface.prepared import code_points

MAX_D = MAX_R = 65_536
MAX_Q = 16_384
# The two-candidate Router with one-character prompts: every other witness grows from it.
BASE_D, BASE_R = measured(prompted_router("a"))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


def refused(raised: Any, field: str) -> None:
    assert isinstance(raised, sf.PlanningError), raised
    assert (raised.code, raised.permanent, raised.details) == (
        "invalid_request",
        True,
        {"field": field},
    )


def dollar_router(r_bytes: int) -> tuple[sf.Router, int]:
    """A Router whose ``R`` is ``r_bytes`` mostly from ``$`` (six bytes each in ``R``, one in
    ``D``), and its ``D``: ``D`` stays far under its bound."""

    room = r_bytes - BASE_R
    dollars, pad = divmod(room, 6)
    router = prompted_router("a" + "$" * dollars + "a" * pad, code_prompt="a")
    return router, BASE_D + dollars + pad


def accented_router(d_bytes: int) -> tuple[sf.Router, int]:
    """A Router whose ``D`` is ``d_bytes`` mostly from ``é`` (six bytes each in ``D``, two in
    ``R``), and its ``R``: ``R`` stays far under its bound."""

    accents = 10_000
    pad = d_bytes - BASE_D - 6 * accents
    router = prompted_router("a" + "é" * accents + "a" * pad, code_prompt="a")
    return router, BASE_R + 2 * accents + pad


@MODES
def test_r_at_its_bound_is_stored_while_d_is_far_under(mode: str) -> None:
    router, d_bytes = dollar_router(MAX_R)
    engine = Inputs()

    value = prepare(engine, mode, "prepare_router_definition", router)

    assert measured(router) == (d_bytes, MAX_R)
    assert d_bytes < MAX_D // 2
    assert engine.log == [CAPABILITIES, PUT_DEFINITION]
    assert engine.sent[0].content == canonical(definition(router))
    assert value.size_bytes == d_bytes


@MODES
def test_r_one_byte_over_is_refused_by_name_and_nothing_is_sent(mode: str) -> None:
    router, d_bytes = dollar_router(MAX_R + 1)
    engine = Inputs()

    raised = prepare(engine, mode, "prepare_router_definition", router)

    refused(raised, "definition")
    assert "64 KiB" in str(raised)
    assert d_bytes < MAX_D // 2
    assert engine.log == []


@MODES
def test_d_at_its_bound_is_stored_while_r_is_far_under(mode: str) -> None:
    router, r_bytes = accented_router(MAX_D)
    engine = Inputs()

    value = prepare(engine, mode, "prepare_router_definition", router)

    assert measured(router) == (MAX_D, r_bytes)
    assert r_bytes < MAX_R // 2
    assert engine.log == [CAPABILITIES, PUT_DEFINITION]
    assert len(engine.sent[0].content) == value.size_bytes == MAX_D


@MODES
def test_d_one_byte_over_is_refused_though_its_router_compiles(mode: str) -> None:
    router, r_bytes = accented_router(MAX_D + 1)
    engine = Inputs()

    raised = prepare(engine, mode, "prepare_router_definition", router)

    # WHY measured: the compile, and so R, accepts this Router; only D is over.
    assert measured(router) == (MAX_D + 1, r_bytes)
    refused(raised, "definition")
    assert "canonical JSON" in str(raised)
    assert engine.log == []


@MODES
@pytest.mark.parametrize(
    "prompt",
    ["lone \ud800 surrogate", "a DEL \x7f"],
    ids=["lone-surrogate", "del"],
)
def test_a_definition_this_sdk_could_never_send_is_refused_unsent(mode: str, prompt: str) -> None:
    engine = Inputs()

    raised = prepare(engine, mode, "prepare_router_definition", prompted_router(prompt))

    refused(raised, "definition")
    assert engine.log == []


def test_an_unsupported_router_shape_is_refused_unsent() -> None:
    engine = Inputs()
    router = vote_router(default=sf.Model("provider/default"))

    raised = prepare(engine, "sync", "prepare_router_definition", router)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.permanent) == ("recipe_not_supported", True)
    assert engine.log == []


@MODES
@pytest.mark.parametrize(
    "question",
    [
        pytest.param("é" * (MAX_Q // 2), id="at-bound-multibyte"),
        pytest.param(" \n\t ", id="whitespace"),
        pytest.param("e\u0301", id="unnormalized"),
        pytest.param("$ \x7f \U0001f600", id="dollar-del-astral"),
    ],
)
def test_a_question_is_stored_as_its_exact_utf8_bytes(mode: str, question: str) -> None:
    engine = Inputs()

    value = prepare(engine, mode, "prepare_router_question", question)

    assert engine.log == [CAPABILITIES, PUT_QUESTION]
    assert engine.sent[0].content == question.encode("utf-8")
    assert value.size_bytes == len(question.encode("utf-8"))
    # INVARIANT (C17): the code points travel with the value, never the text.
    assert code_points(value) == len(question)


@MODES
@pytest.mark.parametrize(
    "question",
    [
        pytest.param("é" * (MAX_Q // 2) + "a", id="one-byte-over"),
        pytest.param("", id="empty"),
        pytest.param("lone \udc00 surrogate", id="lone-surrogate"),
    ],
)
def test_a_question_the_engine_would_refuse_is_refused_unsent(mode: str, question: str) -> None:
    engine = Inputs()

    raised = prepare(engine, mode, "prepare_router_question", question)

    refused(raised, "input")
    assert engine.log == []


@MODES
def test_a_vote_definition_reads_the_catalog_once_then_checks_then_stores(mode: str) -> None:
    engine = Inputs(operators=(operator_catalog(),))
    router = vote_router()

    value = prepare(engine, mode, "prepare_router_definition", router)

    assert engine.log == [OPERATORS, CAPABILITIES, PUT_DEFINITION]
    assert engine.sent[0].content == canonical(definition(router, PINS))
    assert value.size_bytes == len(canonical(definition(router, PINS)))


@MODES
def test_a_warm_catalog_is_read_again_and_its_304_counts(mode: str) -> None:
    engine = Inputs(operators=(operator_catalog(), operator_catalog(304)))
    router = vote_router()

    value = prepare(engine, mode, "prepare_router_definition", router, router)

    # WHY read again within max-age: the definition pins the catalog the Engine serves now.
    assert engine.log == [OPERATORS, CAPABILITIES, PUT_DEFINITION] * 2
    reads = [request for request in engine.requests if request.url.path == "/v1/operators"]
    assert reads[1].headers["If-None-Match"] == '"v1"'
    assert isinstance(value, sf.PreparedRouterDefinition)


@MODES
def test_a_cold_304_catalog_is_an_engine_contract_error(mode: str) -> None:
    engine = Inputs(operators=(operator_catalog(304),))

    raised = prepare(engine, mode, "prepare_router_definition", vote_router())

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.status, raised.permanent) == ("engine_contract_error", 304, True)
    assert engine.log == [OPERATORS]


@MODES
def test_an_oversized_vote_definition_is_refused_after_its_one_catalog_read(mode: str) -> None:
    engine = Inputs(operators=(operator_catalog(),))
    candidates = {
        label: {"model": sf.Model(f"provider/{label}", prompt="$" * 6_000)}
        for label in ("general", "code", "math")
    }

    raised = prepare(engine, mode, "prepare_router_definition", vote_router(candidates=candidates))

    refused(raised, "definition")
    assert engine.log == [OPERATORS]

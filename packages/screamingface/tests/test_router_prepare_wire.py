"""Preparing a Router input sends one fresh capability read, then one PUT of its exact bytes (C14).

FEATURE: Unit 6 prepared Router inputs (C14). ``client.prepare_router_question(text)`` PUTs
the question's strict UTF-8 bytes as ``text/plain; charset=utf-8``;
``client.prepare_router_definition(router)`` PUTs the canonical C3 bytes of the Router's ``D`` as
``application/json``. Each first reads the Engine's capabilities afresh and needs ``router-v1``
and ``router-input-ref-v1``. The PUT carries no execution capability and mints none. The value
returned is the receipt the Engine answered; only a preparation makes one.
STORY: as a researcher, I store a long Router definition or question once and get back a typed
value I can route with, which tells me its digest, size and expiry.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import pytest
from _inline_router_fixtures import CLASSIFIERS, MINT, ROOT, scoring_router
from _prepared_input_fixtures import (
    INPUT_REF_ID,
    MODES,
    PUT_DEFINITION,
    PUT_QUESTION,
    Inputs,
    client,
    lost,
    prepare,
    quiet_retries,
)
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document

import screamingface as sf
from screamingface._evaluation.router_ir import definition

QUESTION = "Quelle intégrale résout ceci ? $x$ \x7f"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


@MODES
def test_a_question_is_put_once_as_its_unchanged_utf8_bytes(mode: str) -> None:
    engine = Inputs()
    raw = QUESTION.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()

    value = prepare(engine, mode, "prepare_router_question", QUESTION)

    assert engine.log == [CAPABILITIES, PUT_QUESTION]
    (request,) = engine.sent
    assert request.method == "PUT"
    assert request.url.path == f"/v1/router-inputs/question/sha256/{digest}"
    assert request.url.query == b""
    assert request.content == raw
    assert request.headers["content-type"] == "text/plain; charset=utf-8"
    assert request.headers["content-length"] == str(len(raw))
    # INVARIANT: preparation is never an execution, so it carries no capability.
    assert "url4-capability" not in request.headers
    assert isinstance(value, sf.PreparedRouterQuestion)
    assert (value.sha256, value.size_bytes) == (f"sha256:{digest}", len(raw))
    assert value.expires_at == datetime(2026, 12, 20, 18, 30, tzinfo=UTC)
    # INVARIANT: the value never holds or shows the question's text.
    assert "intégrale" not in repr(value)
    assert not any(isinstance(item, str) and "intégrale" in item for item in _slots(value))


@MODES
def test_a_definition_is_put_as_the_canonical_c3_bytes_of_d_with_its_revision(mode: str) -> None:
    engine = Inputs()
    router = scoring_router()
    d = definition(router, None)
    raw = json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    preimage = {"scheme": "router-definition-v1", "definition": d}
    revision = json.dumps(preimage, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(raw).hexdigest()

    value = prepare(engine, mode, "prepare_router_definition", router)

    assert engine.log == [CAPABILITIES, PUT_DEFINITION]
    (request,) = engine.sent
    assert request.url.path == f"/v1/router-inputs/definition/sha256/{digest}"
    assert request.content == raw
    assert request.headers["content-type"] == "application/json"
    assert "url4-capability" not in request.headers
    assert isinstance(value, sf.PreparedRouterDefinition)
    assert value.sha256 == f"sha256:{digest}"
    assert value.size_bytes == len(raw)
    assert value.revision == "sha256:" + hashlib.sha256(revision.encode()).hexdigest()
    # WHY distinct: the revision covers the domain-separated preimage, the digest the raw bytes.
    assert value.revision != value.sha256


def test_preparation_never_mints_runs_or_answers() -> None:
    engine = Inputs()

    prepare(engine, "sync", "prepare_router_question", QUESTION)
    prepare(engine, "sync", "prepare_router_definition", scoring_router())

    assert not {MINT, ROOT, CLASSIFIERS, "register"} & set(engine.log)


@MODES
@pytest.mark.parametrize(
    "advertised",
    [(ROUTER_ID,), (INPUT_REF_ID,), ()],
    ids=["no-input-ref", "no-router", "none"],
)
def test_preparation_needs_router_and_input_ref_ids_before_any_put(
    mode: str, advertised: tuple[str, ...]
) -> None:
    # WHY built here: an httpx.Response is read once, so no two cases may share one.
    engine = Inputs(capabilities=(document(*advertised),))

    raised = prepare(engine, mode, "prepare_router_question", QUESTION)

    assert isinstance(raised, sf.EngineCapabilityError)
    assert engine.log == [CAPABILITIES]


@MODES
def test_a_refused_or_lost_capability_read_keeps_its_category(mode: str) -> None:
    from _prepared_input_fixtures import problem

    denied = Inputs(capabilities=(problem(401),))
    unreachable = Inputs(capabilities=(lost(),))

    assert isinstance(prepare(denied, mode, "prepare_router_question", "q"), sf.AuthenticationError)
    raised = prepare(unreachable, mode, "prepare_router_definition", scoring_router())
    assert isinstance(raised, sf.EngineUnavailableError)
    assert denied.log == [CAPABILITIES]
    assert unreachable.log == [CAPABILITIES]


@MODES
@pytest.mark.parametrize(
    ("method", "value"),
    [
        ("prepare_router_question", b"bytes are not text"),
        ("prepare_router_question", None),
        ("prepare_router_definition", "router"),
        ("prepare_router_definition", None),
    ],
)
def test_a_value_of_the_wrong_type_is_refused_before_any_request(
    mode: str, method: str, value: object
) -> None:
    engine = Inputs()

    assert isinstance(prepare(engine, mode, method, value), TypeError)
    assert engine.log == []


def test_a_closed_client_prepares_nothing() -> None:
    engine = Inputs()
    session = client(engine)
    session.close()

    with pytest.raises(RuntimeError, match="closed"):
        session.prepare_router_question(QUESTION)
    assert engine.log == []


@pytest.mark.parametrize("value_type", ["PreparedRouterDefinition", "PreparedRouterQuestion"])
def test_values_are_minted_only_by_a_preparation(value_type: str) -> None:
    assert value_type in sf.__all__
    with pytest.raises(TypeError, match="prepare_router_"):
        getattr(sf, value_type)()


def test_one_receipt_makes_equal_values_and_another_a_different_one() -> None:
    engine = Inputs()

    first = prepare(engine, "sync", "prepare_router_question", QUESTION)
    again = prepare(engine, "sync", "prepare_router_question", QUESTION)
    other = prepare(engine, "sync", "prepare_router_question", QUESTION + "!")

    assert first == again
    assert hash(first) == hash(again)
    assert first != other


def _slots(value: object) -> list[object]:
    names = [name for cls in type(value).__mro__ for name in getattr(cls, "__slots__", ())]
    return [getattr(value, name) for name in names if hasattr(value, name)]

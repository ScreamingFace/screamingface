"""The limit of 256 Routers in one evaluation, checked on the public path against a real Engine.

FEATURE (C16): a Fusion of 256 Routers runs whole; one more is refused before anything is sent.
The two counts are the limit of the contract, not a recommended size.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _multi_router_benchmark import EXPECTED_ANSWER
from _multi_router_engine import Record, running_stack
from _multi_router_gateway import CHAT, CLASSIFY, MODELS, WRITER, FakeGateway

import screamingface as sf

pytestmark = pytest.mark.e2e

LIMIT = 256
CLASSIFIER = "acme/classifier"


def fusion_of(count: int) -> sf.Recipe:
    """``count`` one-candidate Routers. WHY a name: the default one lists every member, and the
    Engine bounds a Candidate's name at 255 characters."""

    routers = [
        sf.Router(
            classifier=sf.ScoringClassifier(CLASSIFIER),
            policy=sf.RoutingPolicy(match="best"),
            select="one",
            candidates={"only": {"model": MODELS[0]}},
            name=f"router-{number}",
        )
        for number in range(1, count + 1)
    ]
    return sf.Fusion(routers, synthesizer=WRITER, name="many")


def test_the_largest_admitted_fusion_runs_every_router_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, record_property: Record
) -> None:
    gateway = FakeGateway(scores={CLASSIFIER: {"only": 1.0}})

    with running_stack(monkeypatch, tmp_path, record_property, gateway) as stack:
        case = stack.evaluate(fusion_of(LIMIT))

    record_property("classifications", len(gateway.sent(CLASSIFY)))
    record_property("chats", len(gateway.sent(CHAT)))
    assert case.output == EXPECTED_ANSWER
    assert stack.requests.count(("POST", "/runs")) == 1
    assert gateway.sent(CLASSIFY) == [CLASSIFIER] * LIMIT
    assert gateway.sent(CHAT) == [*[MODELS[0]] * LIMIT, WRITER]
    answered = {op.operation_id for op in case.operations or () if op.router is not None}
    assert answered == {f"op_router_{number}" for number in range(1, LIMIT + 1)}


def test_one_router_more_is_refused_before_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, record_property: Record
) -> None:
    gateway = FakeGateway(scores={CLASSIFIER: {"only": 1.0}})

    with running_stack(monkeypatch, tmp_path, record_property, gateway) as stack:
        with pytest.raises(sf.PlanningError) as refused:
            stack.evaluate(fusion_of(LIMIT + 1))

    record_property("run_posts", stack.requests.count(("POST", "/runs")))
    record_property("inferences", len(gateway.started))
    assert refused.value.code == "router_definition_invalid"
    assert refused.value.permanent is True
    assert str(LIMIT + 1) in str(refused.value)
    assert ("POST", "/runs") not in stack.requests
    assert gateway.started == []

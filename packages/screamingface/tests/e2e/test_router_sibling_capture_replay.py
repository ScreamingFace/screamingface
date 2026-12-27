"""Three sibling Routers that send the same classifier request: capture, then replay.

FEATURE: Router placement. The Router members of one Fusion ask one classifier about one question,
so their requests are byte-identical. Only the binding in the call key tells them apart. A replay
from the captured copy must give each Router its own decision and its own captured price, and must
call no model.

Real here: the public Client, the recipe compiler and the local Engine App. Simulated: the network
and the Gateway (``CopyGateway``), so these checks say nothing about how the real Gateway stores or
prices a copy. A capture on the local Engine is always ``partial`` for the reason ``local``. The
replay is of an unpublished capture, named by its copy and its url4, not of a published score.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any

import httpx
import pytest
from _multi_router_benchmark import BENCHMARK_ID, EXPECTED_ANSWER
from _multi_router_engine import (
    ENGINE_URL,
    ROUTER_CAPABILITIES,
    require_e2e_lane,
    running_stack,
)
from _multi_router_gateway import CHAT, CLASSIFY, MODELS, WRITER, reply_of
from _router_sibling_capture_replay import CopyGateway, FrozenCopy, add_engine_metadata

import screamingface as sf
from screamingface.case_result import CaseOperation

pytestmark = pytest.mark.e2e

CLASSIFIER = "test/topic-classifier"
CAPABILITIES = (*ROUTER_CAPABILITIES, "classify-frozen-copy-v1")
LABELS = ("astronomy", "geography", "history")
BINDINGS = ("router_1", "router_2", "router_3")
#: Each sibling is sent to another label, so an exchanged entry changes which model answers.
APART = {
    "router_1": {"astronomy": 0.7, "geography": 0.2, "history": 0.1},
    "router_2": {"astronomy": 0.15, "geography": 0.6, "history": 0.25},
    "router_3": {"astronomy": 0.05, "geography": 0.15, "history": 0.8},
}
#: Each sibling is sent to the same label, so an exchanged entry changes the evidence only.
ALIKE = {
    "router_1": {"astronomy": 0.7, "geography": 0.2, "history": 0.1},
    "router_2": {"astronomy": 0.6, "geography": 0.3, "history": 0.1},
    "router_3": {"astronomy": 0.8, "geography": 0.15, "history": 0.05},
}
#: Synthetic prices. No real classifier states one today.
PRICES = {"router_1": "0.001", "router_2": "0.02", "router_3": "0.3"}
UNPRICED: dict[str, str | None] = {binding: None for binding in BINDINGS}
#: What one call cost, which a replay may change; everything else in a decision must stay.
_CALL_FACTS = frozenset({"cost", "engine_attempts", "upstream_attempts", "possibly_billed"})

Record = Callable[[str, object], None]


def _model_of(binding: str, label: str) -> str:
    """The model a sibling sends ``label`` to; no two siblings share one."""

    return MODELS[BINDINGS.index(binding) * len(LABELS) + LABELS.index(label)]


def _recipe() -> sf.Recipe:
    siblings = [
        sf.Router(
            classifier=sf.ScoringClassifier(CLASSIFIER),
            policy=sf.RoutingPolicy(match="best"),
            select="one",
            candidates={label: {"model": _model_of(binding, label)} for label in LABELS},
            default=None,
            name=f"Sibling {binding}",
        )
        for binding in BINDINGS
    ]
    return sf.Fusion(siblings, synthesizer=WRITER)


def _gateway(scores: dict[str, dict[str, float]], **options: Any) -> CopyGateway:
    return CopyGateway(scores={CLASSIFIER: scores["router_1"]}, bound_scores=scores, **options)


@dataclass(frozen=True)
class Session:
    """A Client on a running Engine whose Gateway keeps frozen copies."""

    client: sf.Client
    gateway: CopyGateway
    record: Record
    engine_version: str

    def capture(self) -> tuple[sf.CandidateResult, FrozenCopy]:
        report = self.client.evaluate(
            _recipe(), benchmark=BENCHMARK_ID, capture=True, progress=False
        )
        [captured] = report.candidates
        self.record("captured_copy", captured.pinned_cache)
        assert captured.pinned_cache is not None
        return captured, self.gateway.copies[captured.pinned_cache]

    def replay(self, captured: sf.CandidateResult) -> sf.CandidateResult:
        """Replay ``captured`` from its copy. No check here allows a live inference call."""

        assert captured.pinned_cache is not None
        live = len(self.gateway.started)
        report = self.client.evaluate(
            pinned_cache=captured.pinned_cache, url4=str(captured.url4), progress=False
        )
        [replayed] = report.candidates
        assert len(self.gateway.started) == live, "the replay asked a model"
        assert {call.copy_id for call in self.gateway.replayed} == {captured.pinned_cache}
        return replayed


@contextmanager
def _session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, record: Record, gateway: CopyGateway
) -> Iterator[Session]:
    require_e2e_lane()
    version = add_engine_metadata(monkeypatch, tmp_path / "site")
    # The Client first asks the Scoreboard for a published score of the copy. There is none.
    unpublished = httpx.MockTransport(lambda _request: httpx.Response(404, json={}))
    with (
        running_stack(monkeypatch, tmp_path, record, gateway, capabilities=CAPABILITIES),
        sf.Client(
            engine_url=ENGINE_URL, scoreboard_transport=unpublished, save_results=False
        ) as client,
    ):
        yield Session(client, gateway, record, version)


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items() if key not in _CALL_FACTS}
    return [_plain(item) for item in value] if isinstance(value, list | tuple) else value


def _operations(result: sf.CandidateResult) -> tuple[CaseOperation, ...]:
    [case] = result.cases
    assert case.operations is not None
    return case.operations


def _records(result: sf.CandidateResult) -> dict[str, Any]:
    records = [item.router for item in _operations(result) if item.router is not None]
    return {str(record["router"]): record for record in records}


def _calls(result: sf.CandidateResult, fact: str) -> dict[str, Any]:
    return {key: record["classifier_call"][fact] for key, record in _records(result).items()}


def _selected(result: sf.CandidateResult) -> dict[str, list[tuple[str, str]]]:
    return {
        key: [(row["label"], row["model"]) for row in record["selected"]]
        for key, record in _records(result).items()
    }


def _scores(result: sf.CandidateResult) -> dict[str, dict[str, float]]:
    return {
        key: {row["label"]: row["score"] for row in record["evidence"]["scores"]}
        for key, record in _records(result).items()
    }


def assert_same_decisions(captured: sf.CandidateResult, replayed: sf.CandidateResult) -> None:
    """Each Router has its captured decision, and each operation its captured answer."""

    assert _plain(_records(replayed)) == _plain(_records(captured))
    outputs = [
        {item.operation_id: item.output for item in _operations(result)}
        for result in (captured, replayed)
    ]
    assert outputs[0] == outputs[1]


def assert_costs(result: sf.CandidateResult, expected: Mapping[str, str | None]) -> None:
    """Each Router's classifier call states exactly ``expected``; None is unknown, not zero."""

    stated = {key: None if cost is None else float(cost) for key, cost in expected.items()}
    assert _calls(result, "cost") == stated


def assert_sealed(copy: FrozenCopy, captured: sf.CandidateResult, version: str) -> None:
    """The seal states the Engine's own version and each Router's binding and revision."""

    assert copy.sealed
    revisions = {key: record["revision"] for key, record in _records(captured).items()}
    routers = [{"binding": key, "revision": revisions[key]} for key in BINDINGS]
    assert copy.provenance == {"engine_version": version, "routers": routers}


def _failure_codes(result: sf.CandidateResult) -> set[str]:
    return {failure.code for case in result.cases for failure in case.failures}


def _exchange(copy: FrozenCopy, first: str, second: str, *fields: str) -> None:
    """Exchange ``fields`` of the classifications stored for two siblings."""

    keys = copy.classified()
    one, two = copy.entries[keys[first]], copy.entries[keys[second]]
    copy.entries[keys[first]] = {**one, **{name: two[name] for name in fields}}
    copy.entries[keys[second]] = {**two, **{name: one[name] for name in fields}}


def test_capture_keeps_one_entry_for_each_sibling_of_the_same_request(
    tmp_path: Path, record_property: Record
) -> None:
    require_e2e_lane()
    engine = import_module("screamingface_engine")
    version_before = engine.engine_version()
    gateway = _gateway(APART)
    with (
        pytest.MonkeyPatch.context() as patch,
        _session(patch, tmp_path, record_property, gateway) as session,
    ):
        captured, copy = session.capture()
    # The metadata that this check added is gone again.
    assert engine.engine_version() == version_before

    asked = [call for call in gateway.captured if call.key.kind == "classify"]
    assert len(asked) == len(BINDINGS)
    # The precondition of every check here: one body, one Case, and no other number to tell by.
    assert len({call.body for call in asked}) == 1
    [case_key] = {call.key.case_key for call in asked}
    assert case_key
    assert {call.key.binding: call.key.occurrence for call in asked} == dict.fromkeys(BINDINGS, 0)

    members = [_model_of(binding, label) for binding, label in zip(BINDINGS, LABELS, strict=True)]
    assert gateway.sent(CLASSIFY) == [CLASSIFIER] * 3
    assert sorted(gateway.sent(CHAT)) == sorted([*members, WRITER])
    assert _scores(captured) == APART
    assert _selected(captured) == {
        binding: [(label, model)]
        for binding, label, model in zip(BINDINGS, LABELS, members, strict=True)
    }

    record_property("sealed_provenance", copy.provenance)
    assert_sealed(copy, captured, session.engine_version)
    assert set(copy.entries) == {call.key for call in gateway.captured}
    assert len(copy.entries) == len(BINDINGS) + len(members) + 1
    assert (captured.capture_status, captured.capture_partial_reasons) == ("partial", ("local",))


@pytest.mark.parametrize("prices", [{}, PRICES], ids=["unpriced", "synthetic-price"])
def test_replay_gives_each_sibling_its_own_decision_and_price(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    prices: dict[str, str],
) -> None:
    gateway = _gateway(APART, prices=prices)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture()
        replayed = session.replay(captured)

    # The live-call log the replay is held to did see the capture.
    assert len(gateway.started) == len(gateway.captured) == 7
    # Every stored entry is read exactly once, at its own key, and nothing else is asked.
    assert sorted(call.key for call in gateway.replayed) == sorted(copy.entries)
    assert gateway.missed == []

    assert_same_decisions(captured, replayed)
    [case] = replayed.cases
    assert (case.output, case.failures) == (EXPECTED_ANSWER, ())
    assert replayed.score == captured.score == 1.0
    assert replayed.reproduction is None

    # A live classifier call states no price, also when the Gateway's metadata holds one. The
    # replay reads the captured price as a reference; it spends nothing itself.
    assert_costs(captured, UNPRICED)
    assert_costs(replayed, prices or UNPRICED)
    assert _calls(replayed, "upstream_attempts") == dict.fromkeys(BINDINGS, 0)
    assert _calls(replayed, "possibly_billed") == dict.fromkeys(BINDINGS, False)


def test_an_exchange_that_changes_the_selection_is_a_miss_and_not_a_live_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway(APART)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture()
        _exchange(copy, "router_1", "router_2", "scores")
        with pytest.warns(sf.EvaluationWarning, match="No case of this replay"):
            replayed = session.replay(captured)

    # Each of the two now selects the other's label, whose model it never asked in the capture.
    assert {key.kind for key in gateway.missed} == {"chat"}
    assert "frozen_copy_miss" in _failure_codes(replayed)
    with pytest.raises(AssertionError):
        assert_same_decisions(captured, replayed)


def test_an_exchange_that_keeps_the_selection_is_seen_in_the_decisions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway(ALIKE)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture()
        assert_same_decisions(captured, session.replay(captured))
        _exchange(copy, "router_1", "router_2", "scores")
        replayed = session.replay(captured)

    # This replay succeeds with the same answers, so only the evidence can show the exchange.
    assert (gateway.missed, _failure_codes(replayed)) == ([], set())
    assert _selected(replayed) == _selected(captured)
    assert _scores(replayed) == {
        **ALIKE,
        "router_1": ALIKE["router_2"],
        "router_2": ALIKE["router_1"],
    }
    with pytest.raises(AssertionError):
        assert_same_decisions(captured, replayed)


def test_an_exchanged_price_is_seen_when_every_decision_is_the_same(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway(APART, prices=PRICES)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture()
        _exchange(copy, "router_1", "router_3", "_aigw")
        replayed = session.replay(captured)

    assert_same_decisions(captured, replayed)
    assert_costs(
        replayed, {**PRICES, "router_1": PRICES["router_3"], "router_3": PRICES["router_1"]}
    )
    with pytest.raises(AssertionError):
        assert_costs(replayed, PRICES)


@pytest.mark.parametrize("dropped", BINDINGS)
def test_a_dropped_entry_is_a_miss_and_never_a_live_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    dropped: str,
) -> None:
    gateway = _gateway(APART)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture()
        key = copy.classified()[dropped]
        del copy.entries[key]
        with pytest.warns(sf.EvaluationWarning, match="No case of this replay"):
            replayed = session.replay(captured)

    # The siblings' entries hold an answer to the same body, and none of them is used instead.
    assert gateway.missed == [key]
    assert "frozen_copy_miss" in _failure_codes(replayed)
    assert replayed.score != captured.score


def test_a_store_that_ignores_the_binding_is_seen_in_the_decisions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway(ALIKE, keys_on_binding=False)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture()
        replayed = session.replay(captured)

    # Three captured answers share one entry, and each sibling reads the last one stored.
    assert len([call for call in gateway.captured if call.key.kind == "classify"]) == 3
    assert len(copy.classified()) == 1
    assert (gateway.missed, _selected(replayed)) == ([], _selected(captured))
    [shared] = {tuple(scores.items()) for scores in _scores(replayed).values()}
    assert dict(shared) in ALIKE.values()
    with pytest.raises(AssertionError):
        assert_same_decisions(captured, replayed)


def test_the_replies_that_the_synthesizer_reads_are_each_siblings_own(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway(APART)
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, _copy = session.capture()
        session.replay(captured)

    expected = [
        reply_of(_model_of(binding, label)) for binding, label in zip(BINDINGS, LABELS, strict=True)
    ]
    for log in (gateway.captured, gateway.replayed):
        [prompt] = [call.body.decode() for call in log if f'"{WRITER}"' in call.body.decode()]
        places = [prompt.find(reply) for reply in expected]
        assert -1 not in places
        assert places == sorted(places)

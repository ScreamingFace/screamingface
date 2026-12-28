"""``sf.WithBudget`` around a Router: a replay from the captured copy decides as the capture did.

FEATURE: Router placement, the budget. STORY: as a reader of a score, I can replay it from its
frozen copy and see each budget decision again, with the same spend, and pay for no call.

What is compared: what each decision saw, what it decided, and the outcome of the Case. The spend
of a replay is the captured price of each stored answer. It is not money that the replay paid.

Real here: the public Client, the recipe compiler and the local Engine App. Simulated: the network
and the Gateway (``PricedCopyGateway``), so these checks say nothing about how the real Gateway
stores or prices a copy. A capture on the local Engine is always ``partial`` for the reason
``local``, and the replay is of an unpublished capture.

A live scoring classification states no price today, and its captured answer holds none. The last
checks here store a synthetic one to show what a replay would do with it. They do not claim that
capture and replay agree about a scoring classification that has a price: today they do not.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from _multi_router_benchmark import BENCHMARK_ID
from _multi_router_engine import ENGINE_URL, ROUTER_CAPABILITIES, require_e2e_lane, running_stack
from _multi_router_gateway import CHAT, CLASSIFY
from _router_budget_e2e import (
    CLEAR,
    CODE,
    LATER,
    PRICES,
    SCORER,
    SELECTOR,
    PricedCopyGateway,
    assert_budget,
    classifier_cost,
    decision_of,
    label_router,
    live_metadata,
    router_of,
    scoring_router,
    then_later,
    total,
)
from _router_sibling_capture_replay import EntryKey, FrozenCopy, add_engine_metadata

import screamingface as sf

pytestmark = pytest.mark.e2e

CAPABILITIES = (*ROUTER_CAPABILITIES, "classify-frozen-copy-v1")
BINDING = "router_1"
#: The synthetic price of a stored scoring classification. No real classifier states one today.
SYNTHETIC = 0.015625
#: What a cap leaves free above the spend. It is more than ``SYNTHETIC``, so both fit.
ROOM = 0.03125
#: What one call cost. A replay sends nothing, so these facts of a Router's record may differ.
_CALL_FACTS = frozenset({"cost", "engine_attempts", "upstream_attempts", "possibly_billed"})

Record = Callable[[str, object], None]


@dataclass(frozen=True)
class Session:
    """A Client on a running Engine whose Gateway keeps frozen copies."""

    client: sf.Client
    gateway: PricedCopyGateway

    def capture(self, recipe: sf.Recipe) -> tuple[sf.CandidateResult, FrozenCopy]:
        report = self.client.evaluate(recipe, benchmark=BENCHMARK_ID, capture=True, progress=False)
        [captured] = report.candidates
        assert captured.pinned_cache is not None
        reasons = (captured.capture_status, captured.capture_partial_reasons)
        assert reasons == ("partial", ("local",))
        copy = self.gateway.copies[captured.pinned_cache]
        assert copy.sealed
        return captured, copy

    def replay(self, captured: sf.CandidateResult) -> sf.CandidateResult:
        """Replay ``captured`` from its copy: every answer is stored, and no model is asked."""

        assert captured.pinned_cache is not None
        live = len(self.gateway.started)
        report = self.client.evaluate(
            pinned_cache=captured.pinned_cache, url4=str(captured.url4), progress=False
        )
        [replayed] = report.candidates
        assert len(self.gateway.started) == live, "the replay asked a model"
        assert self.gateway.missed == []
        assert {call.copy_id for call in self.gateway.replayed} == {captured.pinned_cache}
        assert_nothing_sent(_case(replayed))
        return replayed


@contextmanager
def _session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, record: Record, gateway: PricedCopyGateway
) -> Iterator[Session]:
    require_e2e_lane()
    add_engine_metadata(monkeypatch, tmp_path / "site")
    # The Client first asks the Scoreboard for a published score of the copy. There is none.
    unpublished = httpx.MockTransport(lambda _request: httpx.Response(404, json={}))
    with (
        running_stack(monkeypatch, tmp_path, record, gateway, capabilities=CAPABILITIES),
        sf.Client(
            engine_url=ENGINE_URL, scoreboard_transport=unpublished, save_results=False
        ) as client,
    ):
        yield Session(client, gateway)


def _gateway(classifier_prices: Mapping[str, str] | None = None) -> PricedCopyGateway:
    return PricedCopyGateway(
        scores={SCORER: dict(CLEAR)},
        bound_scores={BINDING: dict(CLEAR)},
        prices=dict(classifier_prices or {}),
    )


def _case(result: sf.CandidateResult) -> sf.CaseResult:
    [case] = result.cases
    return case


def _without_call_facts(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _without_call_facts(v) for k, v in value.items() if k not in _CALL_FACTS}
    if isinstance(value, list | tuple):
        return [_without_call_facts(item) for item in value]
    return value


def _routing(case: sf.CaseResult) -> Any:
    """What the Router decided and how each branch ended, without what its calls cost or sent."""

    return _without_call_facts(router_of(case))


def assert_nothing_sent(case: sf.CaseResult) -> None:
    """The record of a replay says that no call of the Router reached a provider."""

    record = router_of(case)
    calls = [record["classifier_call"], *record["branches"]]
    assert len(calls) == 2, "one classifier call and one selected candidate"
    sent = [(call["upstream_attempts"], call["possibly_billed"]) for call in calls]
    assert sent == [(0, False)] * len(calls)


def assert_parity(captured: sf.CandidateResult, replayed: sf.CandidateResult) -> None:
    """The same inputs, the same decision and the same outcome, in the capture and the replay."""

    before, after = _case(captured), _case(replayed)
    assert decision_of(after).to_dict() == decision_of(before).to_dict()
    assert classifier_cost(after) == classifier_cost(before)
    assert _routing(after) == _routing(before)
    assert _outcome(after) == _outcome(before)
    assert replayed.score == captured.score


def _outcome(case: sf.CaseResult) -> tuple[object, ...]:
    assert case.operations is not None
    outputs = {item.operation_id: item.output for item in case.operations}
    return (case.status, case.abstained, case.output, case.failures, outputs)


def _stored(copy: FrozenCopy, model: str) -> EntryKey:
    """The key of the one stored chat answer of ``model``."""

    [key] = [
        key
        for key, answer in copy.entries.items()
        if key.kind == "chat" and answer["model"] == model
    ]
    return key


@pytest.mark.parametrize(
    ("router", "spent", "unpriced", "cost"),
    [
        (scoring_router, PRICES[CODE], 1, None),
        (label_router, total(SELECTOR, CODE), 0, PRICES[SELECTOR]),
    ],
    ids=["scoring-unknown-cost", "label-priced"],
)
@pytest.mark.parametrize("refused", [True, False], ids=["cap-spent", "cap-above"])
def test_a_replay_repeats_each_budget_decision(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    router: Callable[[], sf.Router],
    spent: float,
    unpriced: int,
    cost: float | None,
    refused: bool,
) -> None:
    gateway = _gateway()
    cap = spent if refused else spent + ROOM
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture(then_later(router(), cap))
        replayed = session.replay(captured)

    # The capture did ask the models, so the log that the replay is held to sees such calls.
    assert (LATER in gateway.sent(CHAT)) is not refused
    assert len(gateway.sent(CLASSIFY)) == unpriced
    # Each stored answer is read once, at its own key.
    assert sorted(call.key for call in gateway.replayed) == sorted(copy.entries)
    for result in (captured, replayed):
        assert_budget(_case(result), cap=cap, spent=spent, unpriced=unpriced, refused=refused)
        assert classifier_cost(_case(result)) == cost
    assert_parity(captured, replayed)
    assert captured.score == (0.0 if refused else 1.0)


@pytest.mark.parametrize(
    ("price", "spent", "unpriced", "refused"),
    [(0.5, PRICES[SELECTOR] + 0.5, 0, True), (None, PRICES[SELECTOR], 1, False)],
    ids=["raised", "removed"],
)
def test_a_changed_price_in_the_copy_breaks_the_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    price: float | None,
    spent: float,
    unpriced: int,
    refused: bool,
) -> None:
    gateway = _gateway()
    cap = total(SELECTOR, CODE) + ROOM
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture(then_later(label_router(), cap))
        assert_parity(captured, session.replay(captured))
        key = _stored(copy, CODE)
        answer = {name: value for name, value in copy.entries[key].items() if name != "_aigw"}
        priced = {} if price is None else {"_aigw": live_metadata(price)}
        copy.entries[key] = {**answer, **priced}
        replayed = session.replay(captured)

    # The Router decides as before. Only the spend that the next decision reads is another one.
    assert _routing(_case(replayed)) == _routing(_case(captured))
    assert_budget(_case(replayed), cap=cap, spent=spent, unpriced=unpriced, refused=refused)
    with pytest.raises(AssertionError):
        assert_parity(captured, replayed)


# --- a synthetic price on a stored scoring classification: a replay only, and no parity claim -----


def test_a_synthetic_scoring_price_is_read_by_the_replay_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway({BINDING: str(SYNTHETIC)})
    cap = PRICES[CODE] + ROOM
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, copy = session.capture(then_later(scoring_router(), cap))
        key = copy.classified()[BINDING]
        [attempt] = copy.entries[key]["_aigw"]["usage_accounting"]["attempts"]
        with_price = session.replay(captured)
        del copy.entries[key]["_aigw"]
        without_price = session.replay(captured)

    # The number comes from the captured metadata, and no estimate is involved.
    assert float(attempt["direct_cost"]["amount"]) == SYNTHETIC
    assert classifier_cost(_case(with_price)) == SYNTHETIC
    spent = PRICES[CODE]
    assert_budget(_case(with_price), cap=cap, spent=spent + SYNTHETIC, unpriced=0, refused=False)
    # The live call did not state it, although the Gateway's answer held it.
    for result in (captured, without_price):
        assert classifier_cost(_case(result)) is None
        assert_budget(_case(result), cap=cap, spent=spent, unpriced=1, refused=False)
    # With no price in the copy, which is the case today, capture and replay agree.
    assert_parity(captured, without_price)
    with pytest.raises(AssertionError):
        assert_parity(captured, with_price)


def test_a_synthetic_scoring_price_can_change_what_the_replay_decides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
) -> None:
    gateway = _gateway({BINDING: str(SYNTHETIC)})
    spent = PRICES[CODE]
    cap = spent + SYNTHETIC
    with _session(monkeypatch, tmp_path, record_property, gateway) as session:
        captured, _copy = session.capture(then_later(scoring_router(), cap))
        replayed = session.replay(captured)

    # WHY this is pinned: it is the known limit to settle before a scoring classifier has a price.
    assert_budget(_case(captured), cap=cap, spent=spent, unpriced=1, refused=False)
    assert_budget(_case(replayed), cap=cap, spent=cap, unpriced=0, refused=True)

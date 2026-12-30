"""A tokens Budget cap above 2**53 stays the exact whole number, from the url4 to the Case record.

FEATURE: sf.Budgeted token caps. A float holds every whole number only up to 2**53; above it a cap,
the remaining budget or a spent sum could move by some tokens and change what a Gate sends.
STORY: as a researcher with a very large token cap, a branch that needs one token more than the cap
is not sent, a branch that needs exactly the cap is sent, and the record shows the cap I wrote.
INVARIANT: USD budgets, token numbers up to 2**53 and every other Gate observation keep their
present types and JSON text.
The fake gateway charges 14 tokens (10 in + 4 out) per call.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import pytest
from _gate_world import Gateway, fixture, operations, run_gate
from pydantic import BaseModel, ValidationError
from test_e4c_budget_runs import _call, _decide, _spec

from screamingface_engine.benchmarks.invocation import candidate_budgets
from screamingface_engine.budget import Budget, BudgetCharge, BudgetRefusal, BudgetState, fold
from screamingface_engine.combine.decision import GateCondition, GateDecision, parse_gate_decision
from screamingface_engine.operation_accounting import SignalAccounting
from url4.core.errors import ResolutionError

_LIMIT = 2**53
# 100000000000000016 fits a float exactly, but that float prints as 1.0000000000000002e+17.
_BIG = (_LIMIT + 1, _LIMIT + 2, _LIMIT + 3, 100_000_000_000_000_016, 10**17 + 1, 10**23)
_TOKENS = "budget.remaining:tokens"


def _with_cap(name: str, cap: object) -> str:
    text = fixture(name)
    assert text.count(":tokens=50:") == 1
    return text.replace(":tokens=50:", f":tokens={cap}:")


def _with_estimate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 2  # the decide spec and the join spec
    return text.replace(old, new)


def _gate(record: Mapping[str, Any]) -> dict[str, Any]:
    decision: dict[str, Any] = operations(record)["op_gate_1"]["decision"]
    return decision


def _is_int(value: object, expected: int) -> bool:
    """Equal and an int: a float compares equal to a whole number that it did not keep as text."""
    return type(value) is int and value == expected


def _tokens(spent_in: int, spent_out: int = 0) -> SignalAccounting:
    return SignalAccounting(cost_usd=0.001, tokens_in=spent_in, tokens_out=spent_out)


def _charged(state: BudgetState, signals: SignalAccounting) -> BudgetState:
    return state.apply(
        operation_id="op_model_1", member_id=None, stage="model", signals=signals, cached=False
    )


def _charge(amount: float, left: float) -> dict[str, Any]:
    who = {"operation_id": "op_model_1", "member_id": None, "stage": "model"}
    return who | {"amount": amount, "source": "live", "remaining_after": left}


def _state(unit: str, cap: float, amount: float, left: float) -> dict[str, Any]:
    """The record of a Budget with one charge."""
    sums = {"unit": unit, "cap": cap, "spent": amount, "remaining": left, "unpriced_charges": 0}
    return sums | {"charges": [_charge(amount, left)], "refused": []}


# --- the cap that the url4 declares --------------------------------------------------------------


@pytest.mark.parametrize("cap", _BIG)
def test_a_declared_cap_keeps_every_digit(cap: int) -> None:
    (budget,) = candidate_budgets(_with_cap("budget_tokens.url4", cap))

    assert budget.unit == "tokens"
    assert _is_int(budget.cap, cap)
    assert budget.model_dump_json() == f'{{"unit":"tokens","cap":{cap}}}'
    assert Budget.model_validate_json(budget.model_dump_json()) == budget


@pytest.mark.parametrize(
    ("text", "cap"),
    [
        ("9007199254740993.0", _LIMIT + 1),
        ("9_007_199_254_740_993", _LIMIT + 1),
        ("100000000000000016.000", 100_000_000_000_000_016),
        ("1e23", 10**23),
        ("1.00000000000000001E17", 10**17 + 1),
        ("1e308", 10**308),
    ],
)
def test_every_spelling_of_a_large_whole_cap_is_exact(text: str, cap: int) -> None:
    (budget,) = candidate_budgets(_with_cap("budget_tokens.url4", text))

    assert _is_int(budget.cap, cap)


@pytest.mark.parametrize(
    "text", ["100", "100.0", "1e3", "1_000", "007", f"{_LIMIT - 1}", f"{_LIMIT}"]
)
def test_a_cap_up_to_the_float_limit_keeps_its_type_and_text(text: str) -> None:
    (budget,) = candidate_budgets(_with_cap("budget_tokens.url4", text))

    assert type(budget.cap) is float
    assert budget.model_dump_json() == f'{{"unit":"tokens","cap":{float(text)!r}}}'


# The first three hold a fraction that a float rounds away; it is still a fraction.
_INVALID = (
    "9007199254740993.5 0.99999999999999999999 100000000000000000.00000000001 10.5 0 -5 1e-400"
)


@pytest.mark.parametrize(
    "text", [*_INVALID.split(), *"0e999999999 nan inf 1e309 1e999999999".split(), "9" * 400]
)
@pytest.mark.asyncio
async def test_an_invalid_cap_stops_the_run_before_any_send(text: str) -> None:
    gateway = Gateway({"prov/big": "B", "prov/small": "S"})

    with pytest.raises(ResolutionError) as ran:
        await run_gate(_with_cap("budget_tokens.url4", text), gateway)

    assert ran.value.code == "benchmark_definition_error"
    assert "the candidate budget tokens is not a valid cap" in str(ran.value)
    assert gateway.seen == []


# --- the refusal rule in a whole run -------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", _BIG)
@pytest.mark.parametrize(("over", "sent"), [(-1, 1), (0, 1), (1, 0)])
async def test_a_run_sends_a_branch_up_to_the_exact_cap(cap: int, over: int, sent: int) -> None:
    # BU-16, BU-17: an estimate equal to the cap is sent, one token more is not.
    estimate = cap + over
    candidate = _with_estimate(
        _with_cap("budget_tokens.url4", cap), '{"tokens":100}', f'{{"tokens":{estimate}}}'
    )
    gateway = Gateway({"prov/big": "B", "prov/small": "S"})

    decision = _gate(await run_gate(candidate, gateway))

    assert (gateway.calls("prov/big"), gateway.calls("prov/small")) == (sent, 0)
    assert decision["branch"] == ("then" if sent else None)
    assert _is_int(decision["observed"], cap)
    (view,) = decision["budget"]
    assert _is_int(view["cap"], cap)
    assert _is_int(view["estimate"], estimate)
    assert view["refused"] is (not sent)


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", _BIG)
@pytest.mark.parametrize(("over", "sent"), [(0, 1), (1, 0)])
async def test_a_mixed_budget_counts_the_tokens_already_spent(
    cap: int, over: int, sent: int
) -> None:
    # The first call spent 14 tokens; the USD side of the same Budget keeps its floats.
    candidate = _with_estimate(
        _with_cap("budget_two_units.url4", cap),
        '{"tokens":100,"usd":0.001}',
        f'{{"tokens":{cap - 14 + over},"usd":0.001}}',
    )
    gateway = Gateway({"prov/prep": "P", "prov/big": "B"})

    decision = _gate(await run_gate(candidate, gateway))

    assert (gateway.calls("prov/prep"), gateway.calls("prov/big")) == (1, sent)
    usd, tokens = decision["budget"]
    assert (usd["cap"], usd["spent"], usd["refused"]) == (0.05, 0.001, False)
    assert decision["observed"] == 0.049
    assert _is_int(tokens["cap"], cap)
    assert _is_int(tokens["spent"], 14)
    assert tokens["refused"] is (not sent)


# --- what a decision observes --------------------------------------------------------------------


@pytest.mark.parametrize("cap", _BIG)
@pytest.mark.parametrize(
    ("cmp", "offset", "passed"),
    [(">=", 0, True), (">=", 1, False), (">", 0, False), (">", -1, True), ("<=", -1, False)],
)
def test_a_condition_compares_the_exact_remaining_budget(
    cap: int, cmp: str, offset: int, passed: bool
) -> None:
    spec = _spec(unit="tokens")
    spec["when"] |= {"cmp": cmp, "value": cap - 1 + offset}

    record = _decide(spec, [Budget(unit="tokens", cap=cap)], [_call("model_1", _tokens(1))])

    # A remaining of 2**53 is still a float; every larger one is an int.
    assert record["observed"] == cap - 1
    assert type(record["observed"]) is (int if cap - 1 > _LIMIT else float)
    assert record["when"]["value"] == cap - 1 + offset
    assert record["passed"] is passed


@pytest.mark.parametrize(
    ("cap", "refused"), [(_LIMIT, True), (_LIMIT + 1, True), (_LIMIT + 2, False)]
)
@pytest.mark.parametrize("estimate", [None, 0, 1])
def test_a_spent_sum_above_the_float_limit_is_exact(
    cap: int, refused: bool, estimate: int | None
) -> None:
    # Two provider counts that a float holds, with a sum that it does not: 2**53 + 1.
    prior = [_call("model_1", _tokens(_LIMIT - 1, 2))]
    spec = _spec(estimate=None if estimate is None else {"tokens": estimate}, unit="tokens")

    record = _decide(spec, [Budget(unit="tokens", cap=cap)], prior)

    (view,) = record["budget"]
    assert _is_int(view["spent"], _LIMIT + 1)
    assert record["observed"] == max(cap - _LIMIT - 1, 0)
    # BU-17: spent == cap refuses with no estimate, and an estimate of 0 still fits.
    assert view["refused"] is (False if (cap, estimate) == (_LIMIT + 1, 0) else refused)


@pytest.mark.parametrize("number", _BIG)
def test_a_decision_record_reads_back_the_same_digits(number: int) -> None:
    spec = _spec(unit="tokens", ancestors=())
    spec["when"] |= {"value": number}
    record = _decide(spec, [Budget(unit="tokens", cap=number)], [])

    decision = parse_gate_decision(json.dumps(record))
    text = decision.model_dump_json(by_alias=True)

    assert f'"value":{number}}}' in text
    assert f'"observed":{number},' in text
    assert f'"cap":{number},' in text
    assert parse_gate_decision(text) == decision
    assert decision.model_dump(mode="json", by_alias=True) == record


# --- the Budget records --------------------------------------------------------------------------


@pytest.mark.parametrize("cap", _BIG)
def test_a_budget_state_folds_exact_tokens(cap: int) -> None:
    state = _charged(BudgetState.start(Budget(unit="tokens", cap=cap)), _tokens(3))

    assert (state.cap, state.spent, state.remaining) == (cap, 3.0, cap - 3)
    assert state.charges[0].remaining_after == cap - 3
    text = state.model_dump_json()
    assert f'"cap":{cap},' in text
    assert BudgetState.model_validate_json(text) == state


def test_a_charge_above_the_float_limit_is_exact() -> None:
    state = _charged(
        BudgetState.start(Budget(unit="tokens", cap=10**17 + 1)), _tokens(_LIMIT - 1, 2)
    )

    (sent,) = state.charges
    assert _is_int(sent.amount, _LIMIT + 1)
    assert _is_int(state.spent, _LIMIT + 1)
    assert _is_int(state.remaining, 10**17 - _LIMIT)
    assert BudgetCharge.model_validate_json(sent.model_dump_json()) == sent


@pytest.mark.parametrize("amount", [100_000_000_000_000_016, 100_000_000_000_000_016.0])
def test_a_token_charge_given_as_a_float_counts_as_the_number_it_holds(amount: float) -> None:
    # Beside an exact int cap a float is the number it holds, not 100000000000000020 as it prints.
    state = BudgetState.model_validate(_state("tokens", 10**17 + 17, amount, 1))

    assert (state.spent, state.remaining) == (100_000_000_000_000_016, 1.0)
    assert type(state.charges[0].amount) is type(amount)
    grown = _charged(state, _tokens(1)).model_dump_json()
    assert BudgetState.model_validate_json(grown).remaining == 0
    with pytest.raises(ValidationError, match="must equal"):  # the cap, one token larger
        BudgetState.model_validate_json(grown.replace("17,", "18,", 1))


@pytest.mark.parametrize("numbers", [(1e23, 1e22, 9e22), (1e17, 3.0, 1e17)])
def test_a_token_state_written_as_floats_still_reads_back(numbers: Any) -> None:
    # Records written before the exact numbers: every number is a float that folds as it prints.
    text = json.dumps(_state("tokens", *numbers), separators=(",", ":"))

    read = BudgetState.model_validate_json(text)

    assert read.model_dump_json() == text
    grown = _charged(read, _tokens(3))
    assert [type(n) for n in (grown.cap, grown.spent, grown.remaining)] == [float] * 3
    assert BudgetState.model_validate_json(grown.model_dump_json()) == grown


def test_a_spent_sum_that_passes_the_float_limit_is_an_int() -> None:
    state = BudgetState.start(Budget(unit="tokens", cap=_LIMIT))
    state = _charged(_charged(state, _tokens(_LIMIT - 1)), _tokens(2))
    assert _is_int(state.spent, _LIMIT + 1)
    assert BudgetState.model_validate_json(state.model_dump_json()) == state


def test_an_older_sum_that_was_rounded_to_the_float_limit_still_reads_back() -> None:
    # 2**53 + 1 tokens in a record of floats: no number in it is above the limit.
    record = _state("tokens", 2.0**53, 2.0**53, 0.0)
    record["charges"].append(_charge(1.0, 0.0))
    read = BudgetState.model_validate(record)
    assert read.model_dump() == record
    grown = _charged(read, _tokens(3))
    assert grown.spent == _LIMIT + 4
    assert BudgetState.model_validate_json(grown.model_dump_json()) == grown


@pytest.mark.parametrize("changed", ["spent", "remaining", "amount", "remaining_after"])
@pytest.mark.parametrize(
    ("numbers", "wrong"),
    [
        ((1e23, 1e22, 9e22), 8e22),
        ((10**23, 10**22, 9 * 10**22), 9 * 10**22 - 1),
        ((10**17 + 1, 1, 10**17), 10**17 + 1),
        ((10**17 + 1, 1e17, 1), 2),
        ((2.0**54, _LIMIT + 1, _LIMIT - 1), 2.0**53),
    ],
)
def test_a_token_state_that_does_not_add_up_is_refused(
    numbers: Any, wrong: float, changed: str
) -> None:
    record = _state("tokens", *numbers)
    BudgetState.model_validate(record)
    where = record if changed in record else record["charges"][0]
    where[changed] = wrong

    with pytest.raises(ValidationError, match="must equal"):
        BudgetState.model_validate(record)


@pytest.mark.parametrize("cap", [1e17, 100_000_000_000_000_016.0, 1e23])
def test_a_float_cap_counts_as_the_number_the_float_holds(cap: float) -> None:
    # The cap in the comparison and the cap in the record are one number, not the printed float.
    whole = int(cap)
    spec = _spec(estimate={"tokens": whole + 1}, unit="tokens", ancestors=())

    record = _decide(spec, [Budget(unit="tokens", cap=cap)], [])

    assert _is_int(record["budget"][0]["cap"], whole)
    assert record["budget"][0]["refused"] is True


# --- what must not change ------------------------------------------------------------------------


@pytest.mark.parametrize("model", [Budget, BudgetCharge, BudgetState, GateCondition])
def test_a_written_number_has_the_schema_of_a_read_number(model: type[BaseModel]) -> None:
    # The schema freeze pins the reading side only.
    written = model.model_json_schema(mode="serialization")

    assert written == model.model_json_schema(mode="validation")
    assert '"type": "number"' in json.dumps(written)


def test_a_written_observation_has_the_schema_of_a_number() -> None:
    observed = GateDecision.model_json_schema(mode="serialization")["properties"]["observed"]

    kinds = [kind.get("type") for kind in observed["anyOf"]]
    assert kinds == ["boolean", "number", "string", "array", "null"]


def test_a_usd_budget_keeps_floats_at_any_size() -> None:
    for cap in (0.05, 100, _LIMIT + 1, 10**23):
        budget = Budget(unit="usd", cap=cap)
        assert type(budget.cap) is float
        assert budget.model_dump_json() == f'{{"unit":"usd","cap":{float(cap)!r}}}'
        state = BudgetState.start(budget)
        assert (type(state.remaining), state.remaining) == (float, float(cap))


@pytest.mark.parametrize("built", [False, True])
def test_a_usd_state_from_outside_still_reads_large_integers_as_floats(built: bool) -> None:
    spent, left = _LIMIT + 1, 2**60 - _LIMIT - 1
    state = _state("usd", 2**60, spent, left)
    if built:
        state["charges"] = [BudgetCharge(**_charge(spent, left))]

    read = BudgetState.model_validate(state)

    (charge,) = read.charges
    numbers = (read.cap, read.spent, read.remaining, charge.amount, charge.remaining_after)
    assert [type(number) for number in numbers] == [float] * 5
    assert numbers == (2.0**60, float(spent), float(left), float(spent), float(left))
    assert f'"amount":{float(spent)!r},' in read.model_dump_json()
    assert BudgetState.model_validate_json(read.model_dump_json()) == read


def test_a_refusal_estimate_is_still_a_float() -> None:
    who: Any = {"operation_id": "op_model_1", "member_id": None, "stage": "model"}
    refusal = BudgetRefusal(**who, estimated=_LIMIT + 1, reason="would_exceed_cap")

    assert type(refusal.estimated) is float


def test_a_fold_without_a_unit_keeps_the_float_result() -> None:
    result = fold(float(10**17), [Decimal(_LIMIT + 1), None])

    assert [type(number) for number in result] == [float, float, int]
    assert result == (float(_LIMIT), float(10**17 - _LIMIT), 1)
    # A usd float counts as the number it prints: 1e23 is 10**23 here, not its binary value.
    assert fold(1e23, [Decimal(3 * 10**22)]) == (3e22, 7e22, 0)


@pytest.mark.parametrize("number", [1, _LIMIT])
def test_a_token_integer_up_to_the_float_limit_is_still_a_float(number: int) -> None:
    condition = GateCondition(observe=_TOKENS, cmp=">=", value=number)
    charge = BudgetCharge(**_charge(number, number))

    kept = (condition.value, charge.amount, charge.remaining_after)
    assert [type(value) for value in kept] == [float] * 3
    assert kept == (float(number),) * 3


@pytest.mark.parametrize("observe", ["budget.remaining:usd", "agreement", "chosen:confidence"])
@pytest.mark.parametrize("number", [1, 0.5, *_BIG])
def test_another_gate_number_is_still_a_float(observe: str, number: float) -> None:
    condition = GateCondition(observe=observe, cmp=">=", value=number)

    assert type(condition.value) is float
    assert condition.model_dump(mode="json")["value"] == float(number)


@pytest.mark.parametrize("observed", [_LIMIT + 1, 1, 0.5, True, "A", ["A", "B"], None])
def test_another_gate_observation_keeps_its_present_type(observed: Any) -> None:
    record = _decide(_spec(), [Budget(unit="usd", cap=0.05)], [])

    decision = GateDecision.model_validate(record | {"observed": observed})

    number = isinstance(observed, int | float) and not isinstance(observed, bool)
    expected = float(observed) if number else observed
    assert (type(decision.observed), decision.observed) == (type(expected), expected)


def test_a_small_token_observation_keeps_its_text() -> None:
    record = _decide(_spec(unit="tokens"), [Budget(unit="tokens", cap=100)], [])

    decision = parse_gate_decision(json.dumps(record))

    assert '"observed":100.0,' in decision.model_dump_json()
    assert '"cap":100,"spent":0,' in decision.model_dump_json()

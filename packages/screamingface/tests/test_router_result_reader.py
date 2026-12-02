"""The Client reads a Router's record, its JOIN binding and its definitions (contract C15, readers).

FEATURE: Router Recipe extension. A stored operation may carry the completed Router record under
`router`, `router_N` is the one Router binding that is an operation, and a Candidate result keeps
each prepared Router's `D` as a `router_definitions` row. The Client reads both before any writer.
STORY: as a reader of a stored result, I accept exactly the Router records and rows the Engine
accepts.

INVARIANT: lock-step with the Engine. A repeated or unknown key, a non-finite or Boolean impostor
number, an inconsistent combination, a record naming another operation, a revision that does not
recompute, or a record and its binding's row naming two revisions is refused; a refusal echoes no
authored value; the readers never need Pydantic.
WHY one fixture: the Engine's reader test reads the same tables, so the two lock-step readers
agree; the regex verdicts pin known two-sided differences.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Any

import pytest
from _combine_contract import COMBINE_CONTRACT, ENGINE_APP, requires_engine_app
from url4 import Expression, build
from url4.dag.semantics.ensemble import find_references

from screamingface._evaluation.router_definitions import (
    MAX_DEFINITION_BYTES,
    canonical,
    check_record_revisions,
    check_router_definitions,
    definition_revision,
    read_router_definitions,
)
from screamingface._evaluation.router_records import (
    check_router_decision,
    check_router_operation,
    read_router_decision,
)
from screamingface._operation_bindings import (
    OPERATION_BINDING,
    OPERATION_REFERENCE,
    TOPOLOGY_BINDING,
)
from screamingface.errors import ExecutionError
from screamingface.url4 import _REFERENCE, _calls, _references

_TABLES = ("records", "definitions", "cases", "identity")


def _fixture() -> dict[str, Any]:
    # WHY the guard splits in two: an installed-wheel run has no Engine app, so only the tests of
    # the shared tables skip; a present app with a moved or empty table must fail, not skip.
    if not ENGINE_APP.exists():
        return dict.fromkeys(_TABLES, {})
    loaded = json.loads((COMBINE_CONTRACT / "router_record_cases.json").read_text())
    assert all(loaded[table] for table in _TABLES), "router_record_cases.json lost a table"
    return loaded


_FIXTURE = _fixture()
VECTORS: dict[str, str] = _FIXTURE["records"]
DEFINITIONS: dict[str, dict[str, Any]] = _FIXTURE["definitions"]
SELECTED = VECTORS.get("selected", "")


def _cases(*verdicts: str, records: bool = True) -> list[Any]:
    return [
        pytest.param(base, old, new, id=case_id)
        for case_id, base, old, new, verdict in _FIXTURE["cases"]
        if verdict in verdicts and (base in VECTORS) is records
    ]


def _edited(record: str, old: str, new: str) -> str:
    assert not old or record.count(old) == 1, old
    return record.replace(old, new) if old else record


def _bad(vector: str, old: str, new: str) -> str:
    return _edited(VECTORS[vector], old, new)


def _rows(vector: Any, old: str = "", new: str = "", bindings: Any = ("router_7",)) -> str:
    """Stored rows of one `D`; "@" reads as the revision recomputed from the edited `D`."""
    definition = DEFINITIONS[vector]["definition"] if isinstance(vector, str) else vector
    body = json.dumps(definition, separators=(",", ":"))
    rows = ",".join(f'{{"binding":"{b}","revision":"@","definition":{body}}}' for b in bindings)
    rows = _edited(f"[{rows}]", old, new)
    try:
        revision = definition_revision(json.loads(rows)[0]["definition"])
    except ValueError:  # WHY: a NaN the lenient decoder let through has no revision
        return rows
    return rows.replace('"@"', json.dumps(revision))


def _operation_text(record: str, operation_id: str = "op_router_7") -> str:
    return (
        f'{{"operation_id":"{operation_id}","output":"","finish_reason":"stop",'
        f'"accounting":null,"router":{record}}}'
    )


# --- binding parity -------------------------------------------------------------------------------


_NAMES = (
    "router_7 router_10 router_12 router_7_admit router_7_decide router_7_block router_7_classify "
    "router_7_c1 router_7_open router_7_open_c1 router_7_scores router_7_input router_ router_x "
    "Router_7 xrouter_7 routers_7 router_0 router_01 router_+1 router_\u0661 router_\uff17"
).split()


@pytest.mark.parametrize("name", [*_NAMES, "router_7 ", " router_7", "router_ 7", "router_1\u0661"])
def test_only_a_router_join_is_an_operation_binding(name: str) -> None:
    join = name in ("router_7", "router_10", "router_12")

    assert (OPERATION_BINDING.fullmatch(name) is not None) is join
    assert (TOPOLOGY_BINDING.fullmatch(name) is not None) is join


def test_a_router_reference_ends_at_a_word_boundary() -> None:
    # INVARIANT (C15): a Router is one-based ASCII `router_N`, as the Router vocabulary reads it.
    intent = "$router_7 then $router_7_block, $router_7_decide, $router_0, $router_01, $router_+1 "
    intent += "$router_\u0661 and $router_10, $router_12"

    assert OPERATION_REFERENCE.findall(intent) == ["router_7", "router_10", "router_12"]


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("$router_1\u0661", ["router_1"]),
        ("$router_1\uff17", ["router_1"]),
        ("$router_1\u0301", ["router_1"]),
        ("$router_1\xe9", ["router_1"]),
        ("$router_0", []),
        ("$router_01", []),
        ("$router_\u0661", []),
        ("$router_\uff17", []),
    ],
)
def test_a_router_reference_ends_where_url4_ends_its_name(text: str, names: list[str]) -> None:
    # INVARIANT (C15): url4 reads `$name` as an ASCII identifier, so a non-ASCII character after
    # `$router_1` is literal text; no reader names a zero-based or non-ASCII Router.
    url4_names = sorted(name for name in find_references(text) if OPERATION_BINDING.fullmatch(name))

    assert OPERATION_REFERENCE.findall(text) == names
    assert _REFERENCE.findall(text) == names
    assert url4_names == names


_CALLS = "model_2:0:/p/b($input)!'b', model_3:0:/p/c($input)!'c', router_7:0:/p/r($input)!'r'"


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Price: $$router_7", []),
        ("x$$router_7", []),
        ("$$$router_7", ["router_7"]),
        ("$$$$router_7", []),
        ("$$$router_7\u0661", ["router_7"]),
        ("$model_2 then $$model_3", ["model_2"]),
        ("$$model_3 $router_7 $model_2", ["router_7", "model_2"]),
        ("$model_3 $$router_7 $model_2 $model_3", ["model_3", "model_2"]),
        ("$model_2 $router_7 $model_3 $model_2", ["model_2", "router_7", "model_3"]),
        ("$$$model_2\u0661 $router_7 $model_3\uff11", ["model_2", "router_7", "model_3"]),
        ("$model_\u0661 $model_3\u0663", ["model_3"]),
    ],
)
def test_a_literal_dollar_names_no_call_dependency(text: str, names: list[str]) -> None:
    # INVARIANT (C15): url4 reads `$$` as one literal dollar, left to right, before it reads a
    # reference; a call depends on url4's references only, in text order.
    root = build(f"({_CALLS}, model_1:0:/p/a({{q: '{text}'}})!'a')!$model_1")
    assert isinstance(root, Expression)
    call = _calls(root)["model_1"]
    url4_names = {
        name for name in find_references(call.context) if OPERATION_BINDING.fullmatch(name)
    }

    assert list(call.dependencies) == names
    assert set(names) == url4_names


@pytest.mark.parametrize(
    ("slot", "names"),
    [
        ("$$model_1", ["model_2"]),
        ("x$$model_1", ["model_2"]),
        ("$$$model_1", ["model_1", "model_2"]),
        ("$model_1\u0661", ["model_1", "model_2"]),
        ("$$$model_\u0661", ["model_2"]),
    ],
)
def test_a_literal_dollar_in_a_panel_slot_names_no_member(slot: str, names: list[str]) -> None:
    # INVARIANT (C15): a quorum panel carries the members its slots reference in url4, so a judge
    # reading the panel depends on no escaped member.
    members = f"member_1:1:(model_1:0:/p/a($input)!'a')!'{slot}';required, " + (
        "member_2:1:(model_2:0:/p/b($input)!'b')!'$model_2';required"
    )
    root = build(
        f"(panel_1:0:({members})!*'';quorum=1, judge_1:0:/p/j({{panel: '$panel_1'}})!'j')!$judge_1"
    )
    assert isinstance(root, Expression)

    assert list(_calls(root)["judge_1"].dependencies) == names
    assert ("model_1" in names) == ("model_1" in find_references(slot))


_NAMED = re.compile(rf"{OPERATION_BINDING.pattern.strip('^$')}|panel_[0-9]+|gate_[0-9]+_block")


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("$judge_1\u0661 $synthesis_\uff12 $$$writer_3\u0663", ["judge_1", "writer_3"]),
        ("$panel_1\u0661 $panel_\u0661 $$panel_2 $$$panel_3\uff11", ["panel_1", "panel_3"]),
        ("$gate_3\u0661_block $gate_\u0663_block $gate_4_block\u0661", ["gate_3", "gate_4_block"]),
        ("$gate_2_block $model_2\u0661 $$model_3 $panel_1", ["gate_2_block", "model_2", "panel_1"]),
    ],
)
def test_a_dependency_reference_is_url4s_ascii_name(text: str, names: list[str]) -> None:
    # INVARIANT (C15): url4 reads `$name` as an ASCII identifier; so does dependency extraction.
    assert _references(text) == names
    assert set(names) == {name for name in find_references(text) if _NAMED.fullmatch(name)}


# --- the completed record -------------------------------------------------------------------------


@requires_engine_app
@pytest.mark.parametrize("record", VECTORS.values(), ids=list(VECTORS))
def test_both_readers_return_the_record_as_read(record: str) -> None:
    for read in (read_router_decision(record), check_router_decision(json.loads(record), "r")):
        assert json.dumps(read, ensure_ascii=False, separators=(",", ":")) == record


@requires_engine_app
@pytest.mark.parametrize(("vector", "old", "new"), _cases("accept"))
def test_both_readers_accept_the_engines_variants(vector: str, old: str, new: str) -> None:
    text = _bad(vector, old, new)

    assert read_router_decision(text) == check_router_decision(json.loads(text), "r")


@requires_engine_app
@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse", "refuse-raw"))
def test_the_text_reader_refuses_what_the_engine_refuses(vector: str, old: str, new: str) -> None:
    with pytest.raises(ExecutionError, match="^router decision"):
        read_router_decision(_bad(vector, old, new))


@requires_engine_app
@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse"))
def test_the_mapping_reader_refuses_what_the_engine_refuses(
    vector: str, old: str, new: str
) -> None:
    with pytest.raises(ExecutionError, match="^operations"):
        check_router_decision(json.loads(_bad(vector, old, new)), "operations[0].router")


@requires_engine_app
@pytest.mark.parametrize("number", ["1e999", "NaN", "-Infinity"])
def test_the_mapping_reader_refuses_a_non_finite_number(number: str) -> None:
    # WHY: a mapping a lenient JSON reader decoded can hold one; the text reader never returns it.
    with pytest.raises(ExecutionError, match="finite"):
        check_router_decision(json.loads(SELECTED.replace('"cost":null', f'"cost":{number}')), "r")


@requires_engine_app
def test_a_refusal_names_the_field_never_the_value() -> None:
    with pytest.raises(ExecutionError) as refused:
        read_router_decision(_bad("selected", '"router":"router_7"', '"router":"router_07"'))

    assert "router decision.router" in str(refused.value)
    assert "router_07" not in str(refused.value)


# --- the JOIN operation ---------------------------------------------------------------------------


@requires_engine_app
@pytest.mark.parametrize("record", VECTORS.values(), ids=list(VECTORS))
def test_a_join_operation_carries_its_own_record(record: str) -> None:
    check_router_operation(json.loads(_operation_text(record)), "operations[0]")


@requires_engine_app
@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"operation_id": "op_router_8"}, id="another-routers-operation"),
        pytest.param({"operation_id": "op_gate_7"}, id="a-gate-operation"),
        pytest.param({"accounting": {}}, id="provider-accounting"),
        pytest.param({"charges": []}, id="provider-charges"),
        pytest.param({"combine": {}}, id="combine-evidence"),
        pytest.param({"decision": {}}, id="a-gate-decision"),
    ],
)
def test_a_join_names_its_own_record_and_carries_no_provider_accounting(
    fields: dict[str, object],
) -> None:
    operation = {**json.loads(_operation_text(SELECTED)), **fields}

    with pytest.raises(ExecutionError, match=r"^operations\[0\] is invalid"):
        check_router_operation(operation, "operations[0]")


@requires_engine_app
def test_a_join_record_is_read_strictly() -> None:
    operation = json.loads(_operation_text(_bad("selected", '"version":1', '"version":true')))

    with pytest.raises(ExecutionError, match=r"^operations\[0\]\.router\.policy\.version"):
        check_router_operation(operation, "operations[0]")


@pytest.mark.parametrize("router", [{}, {"router": None}], ids=["absent", "null"])
def test_an_operation_without_a_router_is_not_a_join(router: dict[str, object]) -> None:
    operation = {"operation_id": "op_model_1", "output": "a", "finish_reason": "stop"}

    check_router_operation({**operation, "accounting": {}, **router}, "operations[0]")


# --- the stored Router definitions (C15 `router_definitions`) -------------------------------------


@requires_engine_app
@pytest.mark.parametrize("name", list(DEFINITIONS))
def test_each_definition_keeps_its_c3_revision(name: str) -> None:
    assert definition_revision(DEFINITIONS[name]["definition"]) == DEFINITIONS[name]["revision"]


@requires_engine_app
@pytest.mark.parametrize(("vector", "old", "new"), _cases("accept", "refuse-engine", records=False))
def test_both_readers_return_a_stored_row_as_read(vector: str, old: str, new: str) -> None:
    rows = _rows(vector, old, new)
    # WHY: `vote` keeps an omitted and an explicit `ignore_case`; writing the rows back must keep
    # both, because the revision covers these bytes.
    for read in (read_router_definitions(rows), check_router_definitions(json.loads(rows), "r")):
        assert json.dumps(read, separators=(",", ":")) == rows


@requires_engine_app
@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse", "refuse-client", records=False))
def test_both_readers_refuse_an_invalid_row_without_echo(vector: str, old: str, new: str) -> None:
    rows = _rows(vector, old, new)

    with pytest.raises(ExecutionError, match="^router_definitions") as raw:
        read_router_definitions(rows)
    with pytest.raises(ExecutionError, match="^router_definitions") as decoded:
        check_router_definitions(json.loads(rows), "router_definitions")
    assert "secret" not in str(raw.value) + str(decoded.value)


@requires_engine_app
@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse-raw", records=False))
def test_a_repeated_key_is_refused_from_the_raw_rows(vector: str, old: str, new: str) -> None:
    with pytest.raises(ExecutionError, match="^router_definitions is not strict JSON$"):
        read_router_definitions(_rows(vector, old, new))


_MANY = tuple(sorted(f"router_{n}" for n in range(1, 258)))


@requires_engine_app
@pytest.mark.parametrize(
    ("bindings", "accepted"),
    [(("router_10", "router_2"), True), (("router_2", "router_10"), False)]
    + [(("router_7", "router_7"), False), (_MANY[:256], True), (_MANY, False)],
    ids=["lexical-order", "numeric-order", "a-binding-twice", "256-rows", "257-rows"],
)
def test_rows_are_1_to_256_sorted_by_binding_each_once(bindings: Any, accepted: bool) -> None:
    rows = _rows("v1", bindings=bindings)

    if accepted:
        assert [row["binding"] for row in read_router_definitions(rows)] == list(bindings)
    else:
        with pytest.raises(ExecutionError, match="^router_definitions"):
            read_router_definitions(rows)


@pytest.mark.parametrize("value", [[], None], ids=["empty", "null"])
def test_present_rows_are_never_empty(value: object) -> None:
    with pytest.raises(ExecutionError, match="^router_definitions"):
        read_router_definitions(json.dumps(value))
    with pytest.raises(ExecutionError, match="^router_definitions"):
        check_router_definitions(value, "router_definitions")


@requires_engine_app
@pytest.mark.parametrize(("extra", "accepted"), [(0, True), (1, False)], ids=["64-kib", "over"])
def test_a_definition_is_at_most_64_kib_of_canonical_json(extra: int, accepted: bool) -> None:
    definition = json.loads(json.dumps(DEFINITIONS["v1"]["definition"]))
    params = definition["candidates"][0]["model"]["params"] = {"k": ""}
    params["k"] = "x" * (MAX_DEFINITION_BYTES + extra - len(canonical(definition)))

    if accepted:
        assert len(read_router_definitions(_rows(definition))) == 1
    else:
        with pytest.raises(ExecutionError, match="64 KiB"):
            read_router_definitions(_rows(definition))


def _revised(binding: str, name: str | None) -> Any:
    """The selected record of `binding` naming `D`'s revision; with no `D`, a failed admission."""
    record = _bad("selected", "sha256:" + "a" * 64, DEFINITIONS[name]["revision"]) if name else None
    return read_router_decision(
        (record or VECTORS["failed_admit"]).replace('"router_7"', f'"{binding}"')
    )


@requires_engine_app
@pytest.mark.parametrize(
    ("rows", "records", "verdict"), [pytest.param(*r[1:], id=r[0]) for r in _FIXTURE["identity"]]
)
def test_a_record_names_its_bindings_row_revision(rows: Any, records: Any, verdict: str) -> None:
    stored = [{"binding": binding, **DEFINITIONS[name]} for binding, name in rows]
    rows_read = read_router_definitions(json.dumps(stored))
    records_read = [_revised(binding, name) for binding, name in records]

    if verdict == "accept":
        check_record_revisions(rows_read, records_read)
    else:
        with pytest.raises(ExecutionError, match=r"^router_definitions is invalid \(a router"):
            check_record_revisions(rows_read, records_read)


# --- the base wheel -------------------------------------------------------------------------------


def test_the_reader_needs_no_pydantic_tortoise_or_litellm() -> None:
    probe = (
        "import sys, screamingface._evaluation.router_records\n"
        "import screamingface._evaluation.router_definitions\n"
        "print(sorted({m.partition('.')[0] for m in sys.modules} & {*sys.argv[1:]}))"
    )

    loaded = subprocess.run(
        [sys.executable, "-I", "-c", probe, "pydantic", "tortoise", "litellm"],
        check=True,
        capture_output=True,
        text=True,
    )

    assert loaded.stdout.strip() == "[]"

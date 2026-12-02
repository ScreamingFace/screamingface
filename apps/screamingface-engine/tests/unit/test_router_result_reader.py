"""Stored results read a Router's record, its JOIN binding and its definitions (C15, readers).

FEATURE: Router Recipe extension. A stored operation carries the completed Router record under
`router`, `router_N` is the one Router binding that is an operation, and a Candidate result keeps
each prepared Router's `D` as a `router_definitions` row. STORY: as a reader of a stored result, I
see a Router's record on its JOIN, a root Router abstention as an abstained Case, and each `D`.
INVARIANT: a record or a row is read strictly wherever it is stored; a refusal echoes no authored
value; a JOIN carries no provider accounting; a record and its binding's row name one revision; a
result without a Router keeps its bytes. WHY one fixture: the Client's test reads the same tables,
so the two lock-step readers agree; the regex verdicts pin known two-sided differences.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError
from test_abstain_mark import _answered_evidence, _operations
from test_candidate_result_contract import _candidate, _grade, _scored_case
from test_e4c_gate_attribution import _decision
from test_operation_accounting_contract import _accounting

from screamingface_engine import router_definition
from screamingface_engine.benchmarks import operation_outputs
from screamingface_engine.benchmarks.contract import (
    CANDIDATE_RESULT_SCHEMA_V2,
    CaseAttempt,
    CaseResult,
    OperationOutput,
    decode_candidate_invocation_record,
    encode_candidate_invocation,
)
from screamingface_engine.benchmarks.operation_outputs import (
    attribute_operation_outputs,
    final_operation_abstain_reason,
    final_operation_abstained,
)
from screamingface_engine.router_definition import (
    MAX_DEFINITION_BYTES,
    canonical,
    definition_revision,
    parse_definition_rows,
    read_definition_rows,
)
from screamingface_engine.world import router_spec
from url4 import RelExpr, Source, expr, render, src, text

_DATA = Path(__file__).parent / "data" / "combine_contract"
_FIXTURE = json.loads((_DATA / "router_record_cases.json").read_text())
VECTORS: dict[str, str] = _FIXTURE["records"]
DEFINITIONS: dict[str, dict[str, Any]] = _FIXTURE["definitions"]
SELECTED, DEFAULT, NO_SELECTION = VECTORS["selected"], VECTORS["default"], VECTORS["no_selection"]
ABSTAINED_SYNTHESIS = VECTORS["abstained_synthesis"]
FAILED_CLASSIFY, FAILED_ADMIT = VECTORS["failed_classify"], VECTORS["failed_admit"]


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


def _envelope(operations: str, extra: str = "") -> str:
    return (
        '{"schema":"screamingface.candidate-invocation.v1","status":"completed","output":"",'
        f'"finish_reason":"stop","refusal":null,"execution":null,{extra}"operations":[{operations}]}}'
    )


def _case_with(*operations: Any) -> CaseResult:
    return _scored_case(operations=list(operations))


def _attempt_with(*operations: Any, attempt: int = 1) -> CaseAttempt:
    values = {"attempt": attempt, "status": "scored", "output": "{}", "finish_reason": "stop"}
    extra = {"refusal": None, "grade": _grade(), "failures": [], "operations": list(operations)}
    return CaseAttempt.model_validate(values | extra)


# --- binding parity -------------------------------------------------------------------------------


_NAMES = (
    "router_7 router_10 router_12 router_7_admit router_7_decide router_7_block router_7_classify "
    "router_7_c1 router_7_open router_7_open_c1 router_7_scores router_7_input router_ router_x "
    "Router_7 xrouter_7 routers_7 router_0 router_01 router_+1 router_\u0661 router_\uff17"
).split()


@pytest.mark.parametrize("name", [*_NAMES, "router_7 ", " router_7", "router_ 7", "router_1\u0661"])
def test_only_a_router_join_is_an_operation_binding(name: str) -> None:
    join = name in ("router_7", "router_10", "router_12")
    assert (operation_outputs._BINDING.match(name) is not None) is join
    assert (operation_outputs._FINAL_BLOCK.fullmatch(f"{name}_block") is not None) is join


_ROUTER = "/ensemble/router/v1"


def _step(name: str, step: str, context: str, binding: str) -> Source:
    params = (("binding", binding),)
    path = RelExpr(path=f"{_ROUTER}/{step}", context=context, intent=text(step), params=params)
    return cast(Source, src(path, name=name, weight=0.0))


def _router_sources(n: int) -> tuple[Source, ...]:
    router = f"router_{n}"
    return (
        _step(f"{router}_admit", "admit", "$input", router),
        _step(f"{router}_decide", "decide", f"{{admit: ${router}_admit}}", router),
        _step(router, "join", f"{{admit: ${router}_admit, decision: ${router}_decide}}", router),
    )


def _router_block(n: int) -> Source:
    block = expr(*_router_sources(n), intent=text(f"$router_{n}"))
    return cast(Source, src(block, name=f"router_{n}_block", weight=0.0))


def test_of_the_router_steps_only_the_join_is_attributed() -> None:
    model = _step("model_1", "join", "$input", "model_1")
    candidate = render(expr(model, *_router_sources(7), intent=text("$router_7")))

    operations = attribute_operation_outputs(candidate, [])

    assert operations is not None
    assert [operation.operation_id for operation in operations] == ["op_model_1", "op_router_7"]


# --- a Router abstention at the root --------------------------------------------------------------


def _join(record: str, *, router: str = "router_7", output: str = "") -> OperationOutput:
    text = _operation_text(record.replace('"router_7"', f'"{router}"', 1), f"op_{router}")
    return OperationOutput.model_validate({**json.loads(text), "output": output})


@pytest.mark.parametrize(
    ("record", "output", "reason"),
    [
        pytest.param(NO_SELECTION, "", "no_selection", id="no-selection"),
        pytest.param(ABSTAINED_SYNTHESIS, "", "no_votes", id="abstained-synthesis"),
        pytest.param(SELECTED, "", None, id="answered-empty-output"),
        pytest.param(SELECTED, "an answer", None, id="answered"),
        pytest.param(DEFAULT, "", None, id="default"),
        pytest.param(FAILED_CLASSIFY, "", None, id="failed"),
        pytest.param(FAILED_ADMIT, "", None, id="failed-admit"),
    ],
)
def test_a_root_router_abstention_marks_the_case_abstained(
    record: str, output: str, reason: str | None
) -> None:
    candidate = render(expr(_router_block(7), intent=text("$router_7_block")))
    operations = [_join(record, output=output)]

    assert final_operation_abstained(candidate, operations) is (reason is not None)
    assert final_operation_abstain_reason(candidate, operations) == reason


def test_only_the_root_routers_own_record_marks_the_case() -> None:
    blocks = (_router_block(7), _router_block(8))
    operations = [_join(SELECTED, output="x"), _join(NO_SELECTION, router="router_8")]

    root_7, root_8 = (render(expr(*blocks, intent=text(f"$router_{n}_block"))) for n in (7, 8))

    assert not final_operation_abstained(root_7, operations)
    assert final_operation_abstained(root_8, operations)
    assert not final_operation_abstained(root_7, operations[1:])
    assert not final_operation_abstained(root_7, None)


def test_a_block_whose_intent_is_not_its_join_marks_nothing() -> None:
    block = src(expr(*_router_sources(8), intent=text("pick one")), name="router_8_block")
    candidate = render(expr(block, intent=text("$router_8_block")))
    operations = [_join(NO_SELECTION, router="router_8")]

    assert not final_operation_abstained(candidate, operations)
    assert final_operation_abstain_reason(candidate, operations) is None


# --- the completed record on a stored operation ---------------------------------------------------


@pytest.mark.parametrize("record", VECTORS.values(), ids=list(VECTORS))
def test_a_case_and_an_attempt_keep_the_same_record_byte_for_byte(record: str) -> None:
    operation = json.loads(_operation_text(record))

    case, attempt = _case_with(operation), _attempt_with(operation)

    assert case.operations is not None and attempt.operations is not None
    assert case.operations[0].router == attempt.operations[0].router
    for owner in (case, attempt):
        stored = owner.model_dump(by_alias=True)["operations"][0]
        assert list(stored) == ["operation_id", "output", "finish_reason", "accounting", "router"]
        assert json.dumps(stored["router"], separators=(",", ":")) == record


@pytest.mark.parametrize(("vector", "old", "new"), _cases("accept"))
def test_a_case_and_an_envelope_accept_the_same_variants(vector: str, old: str, new: str) -> None:
    text = _operation_text(_bad(vector, old, new))

    assert _case_with(json.loads(text)).operations is not None
    assert decode_candidate_invocation_record(_envelope(text)).operations is not None


@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse"))
def test_a_case_and_an_attempt_refuse_the_same_record(vector: str, old: str, new: str) -> None:
    operation = json.loads(_operation_text(_bad(vector, old, new)))

    for owner in (_case_with, _attempt_with):
        with pytest.raises(ValidationError):
            owner(operation)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"operation_id": "op_router_8"}, id="another-routers-operation"),
        pytest.param({"operation_id": "op_gate_7"}, id="a-gate-operation"),
        pytest.param({"accounting": _accounting().model_dump()}, id="provider-accounting"),
        pytest.param({"charges": [{"usd": 0.0, "tokens": None}]}, id="provider-charges"),
        pytest.param({"combine": _answered_evidence()}, id="combine-evidence"),
        pytest.param({"decision": _decision(7, "then", result=None)}, id="a-gate-decision"),
    ],
)
def test_a_join_names_its_record_and_carries_no_provider_accounting(fields: dict[str, Any]) -> None:
    operation = {**json.loads(_operation_text(SELECTED)), **fields}

    for owner in (_case_with, _attempt_with):
        with pytest.raises(ValidationError):
            owner(operation)


def test_an_operation_without_a_router_keeps_its_keys() -> None:
    keys = ["operation_id", "output", "finish_reason", "accounting"]
    operation = OperationOutput.model_validate(dict.fromkeys(keys) | {"operation_id": "op_model_1"})

    assert list(operation.model_dump(by_alias=True)) == keys


# --- the Candidate Invocation envelope ------------------------------------------------------------


@pytest.mark.parametrize("record", VECTORS.values(), ids=list(VECTORS))
def test_a_router_envelope_reads_and_writes_back_the_same_bytes(record: str) -> None:
    envelope = _envelope(_operation_text(record))
    got = decode_candidate_invocation_record(envelope)

    assert got.operations is not None and got.operations[0].router is not None
    written = encode_candidate_invocation(
        got.output, got.finish_reason, got.refusal, status=got.status, operations=got.operations
    )
    assert written == envelope


@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse", "refuse-raw"))
def test_an_envelope_refuses_an_invalid_record(vector: str, old: str, new: str) -> None:
    with pytest.raises(ValueError, match="Candidate Invocation result"):
        decode_candidate_invocation_record(_envelope(_operation_text(_bad(vector, old, new))))


_JOINED = _envelope(_operation_text(SELECTED))
_STRICT = {
    "router-in-a-dropped-copy": _envelope("", f'"operations":[{_operation_text(SELECTED)}],'),
    "router-in-the-kept-copy": _envelope(_operation_text(SELECTED), '"operations":[],'),
    "repeated-router": _JOINED.replace('"router":{', '"router":{},"router":{'),
    "repeated-key": _JOINED.replace('"output":""', '"output":"","output":""', 1),
    "router-in-a-dropped-field": _JOINED[:-3] + ',"router":null}]}',
}
_SIGNAL = _answered_evidence().model_copy(update={"declared": {"router": {"source": "sum"}}})
_SIGNAL_OPERATION = _operations(_SIGNAL)[0].model_dump_json(by_alias=True)


@pytest.mark.parametrize("envelope", _STRICT.values(), ids=list(_STRICT))
def test_an_envelope_naming_a_router_is_strict_json_throughout(envelope: str) -> None:
    with pytest.raises(ValueError, match="Candidate Invocation result"):
        decode_candidate_invocation_record(envelope)


@pytest.mark.parametrize("operations", ["", _SIGNAL_OPERATION], ids=["none", "signal-router"])
def test_an_envelope_without_a_router_keeps_its_decoding(operations: str) -> None:
    # WHY pinned: only an operation's `router` field makes it strict; legacy keeps last-key-wins.
    legacy = _envelope(operations).replace('"output":""', '"output":"a","output":"b"', 1)

    assert decode_candidate_invocation_record(legacy).output == "b"


# --- the stored Router definitions (C15 `router_definitions`) -------------------------------------


@pytest.mark.parametrize("name", list(DEFINITIONS))
def test_each_definition_keeps_its_c3_revision(name: str) -> None:
    assert definition_revision(DEFINITIONS[name]["definition"]) == DEFINITIONS[name]["revision"]


def test_the_world_spec_re_exports_the_shared_definition_unchanged() -> None:
    shared = set(router_spec.__all__) & set(router_definition.__all__)

    assert len(router_spec.__all__) == 31 and {"Definition", "field_rule"} <= shared
    assert all(getattr(router_spec, name) is getattr(router_definition, name) for name in shared)


@pytest.mark.parametrize(("vector", "old", "new"), _cases("accept", "refuse-client", records=False))
def test_a_stored_row_is_written_back_byte_for_byte(vector: str, old: str, new: str) -> None:
    rows = _rows(vector, old, new)
    # WHY: `vote` keeps an omitted and an explicit `ignore_case`; a re-dump of the typed `D` would
    # write the omitted default and change both these bytes and the revision they carry.
    stored = _candidate(
        schema=CANDIDATE_RESULT_SCHEMA_V2, router_definitions=json.loads(rows)
    ).as_payload()["router_definitions"]

    assert parse_definition_rows(rows) == stored
    assert json.dumps(stored, separators=(",", ":")) == rows


@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse", "refuse-engine", records=False))
def test_an_invalid_row_is_refused_without_echo(vector: str, old: str, new: str) -> None:
    rows = _rows(vector, old, new)

    with pytest.raises(ValueError, match="^router_definitions") as raw:
        parse_definition_rows(rows)
    with pytest.raises(ValueError, match="^router_definitions") as decoded:
        read_definition_rows(json.loads(rows))
    with pytest.raises(ValidationError):
        _candidate(schema=CANDIDATE_RESULT_SCHEMA_V2, router_definitions=json.loads(rows))
    assert "secret" not in str(raw.value) + str(decoded.value)


@pytest.mark.parametrize(("vector", "old", "new"), _cases("refuse-raw", records=False))
def test_a_repeated_key_is_refused_from_the_raw_rows(vector: str, old: str, new: str) -> None:
    with pytest.raises(ValueError, match="^router_definitions is not strict JSON$"):
        parse_definition_rows(_rows(vector, old, new))


_MANY = tuple(sorted(f"router_{n}" for n in range(1, 258)))


@pytest.mark.parametrize(
    ("bindings", "accepted"),
    [(("router_10", "router_2"), True), (("router_2", "router_10"), False)]
    + [(("router_7", "router_7"), False), (_MANY[:256], True), (_MANY, False)],
    ids=["lexical-order", "numeric-order", "a-binding-twice", "256-rows", "257-rows"],
)
def test_rows_are_1_to_256_sorted_by_binding_each_once(bindings: Any, accepted: bool) -> None:
    rows = _rows("v1", bindings=bindings)

    if accepted:
        assert [row["binding"] for row in parse_definition_rows(rows)] == list(bindings)
    else:
        with pytest.raises(ValueError, match="^router_definitions"):
            parse_definition_rows(rows)


@pytest.mark.parametrize("value", [[], None], ids=["empty", "null"])
def test_only_absent_rows_mean_no_router(value: object) -> None:
    assert "router_definitions" not in _candidate().as_payload()
    with pytest.raises(ValueError, match="^router_definitions is a list"):
        parse_definition_rows(json.dumps(value))
    with pytest.raises(ValidationError):
        _candidate(schema=CANDIDATE_RESULT_SCHEMA_V2, router_definitions=value)


@pytest.mark.parametrize(("extra", "accepted"), [(0, True), (1, False)], ids=["64-kib", "over"])
def test_a_definition_is_at_most_64_kib_of_canonical_json(extra: int, accepted: bool) -> None:
    definition = json.loads(json.dumps(DEFINITIONS["v1"]["definition"]))
    params = definition["candidates"][0]["model"]["params"] = {"k": ""}
    params["k"] = "x" * (MAX_DEFINITION_BYTES + extra - len(canonical(definition)))

    if accepted:
        assert len(parse_definition_rows(_rows(definition))) == 1
    else:
        with pytest.raises(ValueError, match="larger than 64 KiB"):
            parse_definition_rows(_rows(definition))


def _revised(binding: str, name: str | None) -> OperationOutput:
    """The selected record of `binding` naming `D`'s revision; with no `D`, a failed admission."""
    record = _bad("selected", "sha256:" + "a" * 64, DEFINITIONS[name]["revision"]) if name else None
    return _join((record or FAILED_ADMIT).replace('"router_7"', f'"{binding}"'), router=binding)


@pytest.mark.parametrize(
    ("rows", "records", "verdict"), [pytest.param(*r[1:], id=r[0]) for r in _FIXTURE["identity"]]
)
def test_a_record_names_its_bindings_row_revision(rows: Any, records: Any, verdict: str) -> None:
    stored = [{"binding": binding, **DEFINITIONS[name]} for binding, name in rows]
    joins = [_revised(binding, name) for binding, name in records]
    attempts = [_attempt_with(*joins), _attempt_with(*joins, attempt=2)]

    for case in (_case_with(*joins), _scored_case(attempts=attempts)):
        if verdict == "accept":
            assert (
                _candidate(
                    schema=CANDIDATE_RESULT_SCHEMA_V2, cases=[case], router_definitions=stored
                ).router_definitions
                == stored
            )
        else:
            with pytest.raises(ValidationError, match="row revision"):
                _candidate(
                    schema=CANDIDATE_RESULT_SCHEMA_V2, cases=[case], router_definitions=stored
                )


_WITHOUT_RE2 = """import sys
sys.modules["re2"] = None
from screamingface_engine.benchmarks import contract
from screamingface_engine.router_definition import parse_definition_rows
parse_definition_rows(sys.argv[1])
print([name for name in sys.modules if name.endswith("operators.extract")])
try:
    parse_definition_rows(sys.argv[2])
except ModuleNotFoundError as exc:
    print(exc.name)
"""


def test_without_re2_only_a_regex_definition_fails_closed() -> None:
    probe = [sys.executable, "-I", "-c", _WITHOUT_RE2, _rows("v1"), _rows("vote")]

    ran = subprocess.run(probe, check=True, capture_output=True, text=True)

    assert ran.stdout.split() == ["[]", "re2"]

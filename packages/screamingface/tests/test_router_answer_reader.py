"""Private strict reader of C13 ``router-answer.v1`` inline Router envelopes (Unit 6).

FEATURE: Router Recipe extension (contracts C5, C13). The Engine's `/ensemble/router/v1/answer`
entry returns one closed `router-answer.v1` JSON envelope carrying the Router's status, payload,
and completed C5 `screamingface.router-decision.v1` record.
STORY: as a dormant SDK reader, I strictly decode answered, abstained, and failed inline Router
envelopes from the envelope alone while reusing the lock-step C5 validator and adding no public
surface or base dependency.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast

import pytest
from _combine_contract import COMBINE_CONTRACT, ENGINE_APP, requires_engine_app

import screamingface._engine.router_answer as router_answer_module
from screamingface._engine.router_answer import (
    ROUTER_ANSWER_CONTRACT,
    DecodedRouterAnswer,
    RouterAnswerFailure,
    RouterFailurePhase,
    check_router_answer,
    decode_router_answer,
)
from screamingface.errors import ExecutionError

_REV = "sha256:" + "a" * 64
_B1 = {"type": "router-policy", "version": 1, "match": "best", "select": "one"}
_E1 = {"type": "router-policy", "version": 1, "match": "exact", "select": "one"}
_EA = {"type": "router-policy", "version": 1, "match": "exact", "select": "all"}
_BILL = {"engine_attempts": 1, "upstream_attempts": None, "possibly_billed": True}
_UNB = {"engine_attempts": 1, "upstream_attempts": 0, "possibly_billed": False}
_CODE, _MATH, _FB = "acme/code", "acme/math", "acme/fallback"
_ONE, _SUB = (("code", _CODE),), (("math", _MATH), ("code", _CODE))
_RDI, _E403, _E503 = "router_definition_invalid", "aigateway_http_403", "aigateway_http_503"
_NS, _NV, _COU = "no_selection", "no_votes", "combine_operator_unknown"
_REGEX_NONE = {"source": "regex", "labels": [], "unknown": [], "parse": "no_match"}


def _sc(a: float, b: float) -> dict[str, Any]:
    rows = [{"label": "code", "score": a}, {"label": "math", "score": b}]
    return {
        "source": "scoring",
        "model": "acme/clf",
        "contract": "classification-scores-v1",
        "scores": rows,
    }


def _call(b: str = "router_1", *, billed: bool = True) -> dict[str, Any]:
    return {"binding": b, "cost": None, **(_BILL if billed else _UNB)}


def _br(
    role: str, model: str, idx: int | None = None, lbl: str | None = None, **ch: Any
) -> dict[str, Any]:
    att = _BILL if ch.pop("billed", True) else _UNB
    return {
        "role": role,
        "index": idx,
        "label": lbl,
        "model": model,
        "status": "answered",
        "code": None,
        **att,
        **ch,
    }


def _syn(
    kind: str,
    st: str,
    reason: str | None = None,
    code: str | None = None,
    billed: bool | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {"kind": kind, "status": st, "reason": reason, "code": code}
    return doc if billed is None else {**doc, **(_BILL if billed else _UNB)}


def _dec(**ch: Any) -> dict[str, Any]:
    base = {
        "schema": "screamingface.router-decision.v1",
        "router": "router_1",
        "revision": _REV,
        "revision_scheme": "router-definition-v1",
        "policy": dict(_B1),
        "evidence": _sc(0.9, 0.1),
        "outcome": "selected",
        "reason": "unique_max",
        "unknown_labels": [],
        "quorum": None,
        "selected": [{"index": 0, "label": "code", "model": _CODE}],
        "classifier_call": _call(),
        "branches": [_br("candidate", _CODE, 0, "code")],
        "synthesis": None,
        "status": "answered",
        "failure": None,
    }
    return {**base, **ch}


def _dflt(pol: dict[str, Any], ev: dict[str, Any], reason: str, **ch: Any) -> dict[str, Any]:
    return _dec(policy=dict(pol), evidence=ev, outcome="default", reason=reason, selected=[], **ch)


def _nosel(pol: dict[str, Any]) -> dict[str, Any]:
    return _dec(
        policy=dict(pol),
        evidence=_REGEX_NONE,
        outcome=_NS,
        reason="empty",
        selected=[],
        classifier_call=None,
        branches=[],
        status="abstained",
    )


def _sub(
    synth: dict[str, Any] | None,
    st: str,
    code: str | None = None,
    q: dict[str, int] | None = None,
    billed: bool = False,
    brs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    b = brs or [
        _br("candidate", _CODE, 0, "code", billed=billed),
        _br("candidate", _MATH, 1, "math", billed=billed),
    ]
    sel = [
        {"index": 1, "label": "math", "model": _MATH},
        {"index": 0, "label": "code", "model": _CODE},
    ]
    ev = {"source": "llm", "labels": ["math", "code"], "unknown": [], "parse": "ok"}
    return _dec(
        policy=dict(_EA),
        evidence=ev,
        outcome="selected",
        reason="exact",
        selected=sel,
        classifier_call=_call("selector_1", billed=billed),
        branches=b,
        quorum=q or {"floor": 2, "selected": 2, "answered": 2},
        synthesis=synth,
        status=st,
        failure={"phase": "synthesize", "code": code} if code else None,
    )


def _fail(phase: str, code: str, **ch: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "classifier_call": None,
        "evidence": None,
        "outcome": "failed",
        "reason": None,
        "selected": [],
        "unknown_labels": [],
        "branches": [],
        "quorum": None,
        "synthesis": None,
        "status": "failed",
        "failure": {"phase": phase, "code": code},
    }
    if phase in ("input", "admit"):
        base.update(revision=None, revision_scheme=None, policy=None)
    return _dec(**{**base, **ch})


def _env(dec: dict[str, Any], ans: Any = None, **ch: Any) -> dict[str, Any]:
    abstain, fail, st = ch.pop("abstain", None), ch.pop("fail", None), ch.pop("st", dec["status"])
    return {
        "contract": ROUTER_ANSWER_CONTRACT,
        "status": st,
        "answer": ans,
        "abstain_reason": abstain,
        "failure": fail,
        "decision": dec,
        **ch,
    }


def _fobj(phase: Any, code: Any, billed: Any, **extra: Any) -> dict[str, Any]:
    return {"phase": phase, "code": code, "may_have_billed": billed, **extra}


def _dump(doc: Mapping[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def _refuse(payload: Any, *, raw: bool = True) -> ExecutionError:
    with pytest.raises(ExecutionError) as caught:
        decode_router_answer(payload) if raw else check_router_answer(payload)
    assert (caught.value.code, caught.value.permanent) == ("engine_contract_error", True)
    return caught.value


def _drop(doc: dict[str, Any], *path: Any) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    cur: Any = out
    for step in path[:-1]:
        cur = cur[step]
    del cur[path[-1]]
    return out


_DEF_1 = _dflt(_B1, _sc(0.5, 0.5), "tie", branches=[_br("default", _FB)])
_DEF_A = _dflt(
    _EA, _REGEX_NONE, "empty", classifier_call=None, branches=[_br("default", _FB, billed=False)]
)
_NO_1, _NO_A = _nosel(_E1), _nosel(_EA)
_S_MOD = _sub(_syn("model", "answered", billed=True), "answered", billed=True)
_S_VOT = _sub(_syn("vote", "answered"), "answered")
_S_ABV = _sub(_syn("vote", "abstained", _NV), "abstained")
_S_ABM = _sub(_syn("model", "abstained", _NV, billed=False), "abstained")

type _PosCase = tuple[
    dict[str, Any], str, tuple[tuple[str, str], ...], str | None, str | None, str | None
]
_POS: dict[str, _PosCase] = {
    "select-one": (_env(_dec(), "42"), "selected", _ONE, _CODE, "42", None),
    "empty-ans": (_env(_dec(), ""), "selected", _ONE, _CODE, "", None),
    "multibyte": (_env(_dec(), "réponse-😀"), "selected", _ONE, _CODE, "réponse-😀", None),
    "default-one": (_env(_DEF_1, "fb"), "default", (), _FB, "fb", None),
    "subset-model": (_env(_S_MOD, "syn"), "selected", _SUB, None, "syn", None),
    "subset-vote": (_env(_S_VOT, "5"), "selected", _SUB, None, "5", None),
    "default-sub": (_env(_DEF_A, "fb"), "default", (), None, "fb", None),
    "no-sel-one": (_env(_NO_1, abstain=_NS), "none", (), None, None, _NS),
    "no-sel-all": (_env(_NO_A, abstain=_NS), "none", (), None, None, _NS),
    "synth-vote-abs": (_env(_S_ABV, abstain=_NV), "selected", _SUB, None, None, _NV),
    "synth-model-abs": (_env(_S_ABM, abstain=_NV), "selected", _SUB, None, None, _NV),
}


@pytest.mark.parametrize("case", list(_POS.values()), ids=list(_POS))
def test_decodes_valid_answered_and_abstained_envelopes(case: _PosCase) -> None:
    # INVARIANT (C13): route, selected, and selected_model decode from the envelope alone;
    # answered "" stays answered and never becomes an abstention.
    doc, route, selected, model, ans, abstain = case
    raw = _dump(doc)
    for d in (
        decode_router_answer(raw),
        decode_router_answer(raw.encode()),
        check_router_answer(doc),
    ):
        assert isinstance(d, DecodedRouterAnswer)
        assert (d.contract, d.status, d.answer, d.abstain_reason, d.failure) == (
            ROUTER_ANSWER_CONTRACT,
            doc["status"],
            ans,
            abstain,
            None,
        )
        assert (d.route, d.selected, d.selected_model) == (route, selected, model)
        assert d.decision["router"] == "router_1"


def test_accepts_escaped_valid_surrogate_pair_in_answer() -> None:
    raw = _dump(_env(_dec(), "PH")).replace("PH", "\\ud83d\\ude00")
    assert decode_router_answer(raw.encode("utf-8")).answer == "😀"


_RIM, _REI, _QNM = "router_input_missing", "router_evidence_invalid", "quorum_not_met"
_Q1 = {"floor": 2, "selected": 2, "answered": 1}
_C0U = _br("candidate", _CODE, 0, "code", billed=False)
_QU = [_C0U, _br("candidate", _MATH, 1, "math", status="failed", code=_E403, billed=False)]
_QM = [_C0U, _br("candidate", _MATH, 1, "math", status="failed", code=_E403, billed=True)]
_F_GEN = _dec(
    classifier_call=_call(billed=False),
    branches=[_br("candidate", _CODE, 0, "code", status="failed", code=_E503)],
    status="failed",
    failure={"phase": "generate", "code": _E503},
)
_F_DEF = _dflt(
    _B1,
    _sc(0.5, 0.5),
    "tie",
    classifier_call=_call(billed=False),
    branches=[_br("default", _FB, status="failed", code=_E403)],
    status="failed",
    failure={"phase": "default", "code": _E403},
)
_SMU = _sub(_syn("model", "failed", code=_E503, billed=False), "failed", _E503)
_SMB = _sub(_syn("model", "failed", code=_E503, billed=True), "failed", _E503)
type _FailCase = tuple[dict[str, Any], bool, str]
_FAILS: dict[str, _FailCase] = {
    "input": (_fail("input", _RIM), False, "failed"),
    "admit": (_fail("admit", _RDI), False, "failed"),
    "clf-unb": (_fail("classify", _E503, classifier_call=_call(billed=False)), False, "failed"),
    "clf-bill": (_fail("classify", _E403, classifier_call=_call(billed=True)), True, "failed"),
    "dec-unb": (_fail("decide", _REI, policy=dict(_E1)), False, "failed"),
    "gen-bill": (_F_GEN, True, "selected"),
    "def-bill": (_F_DEF, True, "default"),
    "q-unb": (_sub(None, "failed", _QNM, _Q1, brs=_QU), False, "selected"),
    "q-mixed": (_sub(None, "failed", _QNM, _Q1, brs=_QM), True, "selected"),
    "pre-att": (_sub(None, "failed", _E503), False, "selected"),
    "vote-err": (_sub(_syn("vote", "failed", code=_COU), "failed", _COU), False, "selected"),
    "mod-unb": (_SMU, False, "selected"),
    "mod-bill": (_SMB, True, "selected"),
}


@pytest.mark.parametrize("case", list(_FAILS.values()), ids=list(_FAILS))
def test_decodes_failed_envelopes_across_all_c11_phases_and_billing_states(case: _FailCase) -> None:
    dec, billed, route = case
    phase, code = cast("RouterFailurePhase", dec["failure"]["phase"]), str(dec["failure"]["code"])
    d = decode_router_answer(_dump(_env(dec, fail=_fobj(phase, code, billed))).encode("utf-8"))
    got = (d.status, d.answer, d.abstain_reason, d.route, d.selected_model)
    assert got == ("failed", None, None, route, None)
    assert d.failure == RouterAnswerFailure(phase=phase, code=code, may_have_billed=billed)


def test_refuses_malformed_raw_bytes_and_json_strictly() -> None:
    ok = _dump(_env(_dec(), "x"))
    fl = _dump(_env(_fail("admit", _RDI), fail=_fobj("admit", _RDI, False)))
    for payload in (None, 123, {}, b"", "not json", '{"a":1} x', "[]", "null"):
        _refuse(payload)
    for payload in (
        b"\xef\xbb\xbf" + ok.encode(),
        "\ufeff" + ok,
        ok.encode("utf-16"),
        ok.encode("utf-32"),
        b'{"contract":"\xff"}',
        '{"answer":"\ud800"}',
        _dump(_env(_dec(), "PH")).replace("PH", "\\ud800"),
        ok.replace('"status":"answered"', '"status":"answered","status":"answered"'),
        fl.replace('"phase":"admit"', '"phase":"admit","phase":"admit"'),
        ok.replace('"router":"router_1"', '"router":"router_1","router":"router_1"'),
        ok.replace("0.9", "NaN"),
        ok.replace("0.9", "1e400"),
        "[" * 1200 + "]" * 1200,
    ):
        _refuse(payload)


def _bad_envs() -> dict[str, dict[str, Any]]:
    ok, fa = _dec(), _fail("admit", _RDI)
    fb = _fail("classify", _E403, classifier_call=_call(billed=True))
    fo = _fobj("admit", _RDI, False)
    return {
        "wrong-contract": _env(ok, "x", contract="routed-answer-v1"),
        "null-contract": _env(ok, "x", contract=None),
        "extra-key": {**_env(ok, "x"), "extra": 1},
        "missing-key": _drop(_env(ok, "x"), "failure"),
        "bad-status": _env(ok, "x", st="ok"),
        "int-status": _env(ok, "x", st=123),
        "ans-as-abs": _env(ok, abstain=_NS, st="abstained"),
        "ans-as-fail": _env(ok, fail=fo, st="failed"),
        "abs-as-ans": _env(_NO_1, "", st="answered"),
        "fail-as-ans": _env(fa, "", st="answered"),
        "ans-null": _env(ok, None),
        "ans-int": _env(ok, 42),
        "ans-bool": _env(ok, True),
        "ans-abstain": _env(ok, "x", abstain=_NS),
        "ans-fail": _env(ok, "x", fail=fo),
        "abs-empty": _env(_NO_1, "", abstain=_NS),
        "abs-null": _env(_NO_1, abstain=None),
        "abs-int": _env(_NO_1, abstain=1),
        "nosel-wrong": _env(_NO_1, abstain=_NV),
        "synth-nosel": _env(_S_ABV, abstain=_NS),
        "synth-ev": _env(_S_ABV, abstain="exact"),
        "synth-other": _env(_S_ABV, abstain="cut_not_met"),
        "abs-fail": _env(_NO_1, abstain=_NS, fail=fo),
        "fail-null": _env(fa, fail=None),
        "fail-list": _env(fa, fail=[]),
        "fail-ans": _env(fa, "", fail=fo),
        "fail-abs": _env(fa, abstain=_NS, fail=fo),
        "fail-miss": _env(fa, fail={"phase": "admit", "code": _RDI}),
        "fail-extra": _env(fa, fail=_fobj("admit", _RDI, False, extra=1)),
        "fail-phase": _env(fa, fail=_fobj("classify", _RDI, False)),
        "fail-code": _env(fa, fail=_fobj("admit", "router_unsupported", False)),
        "fail-int-bill": _env(fa, fail=_fobj("admit", _RDI, 0)),
        "fail-bill-hi": _env(fa, fail=_fobj("admit", _RDI, True)),
        "fail-bill-lo": _env(fb, fail=_fobj("classify", _E403, False)),
        "c5-no-sel-m": _env(_drop(ok, "selected", 0, "model"), "x"),
        "c5-no-br-m": _env(_drop(ok, "branches", 0, "model"), "x"),
    }


_BAD = _bad_envs()


@pytest.mark.parametrize("doc", list(_BAD.values()), ids=list(_BAD))
def test_refuses_invalid_envelope_variants_and_c5_mismatches(doc: dict[str, Any]) -> None:
    _refuse(_dump(doc))
    _refuse(doc, raw=False)


def test_decoded_envelope_immutability_non_echo_and_direct_object_refusals() -> None:
    for bad in (None, [], "text", _env(_dec(), "\ud800")):
        _refuse(bad, raw=False)
    secret = "TOP_SECRET_MARKER"
    for bad in (
        _env(_dec(), secret, contract=secret),
        _env(_NO_1, abstain=secret),
        {**_env(_dec(), secret), secret: 1},
        _env(_fail("admit", _RDI), fail=_fobj("admit", secret, False)),
    ):
        assert secret not in str(_refuse(_dump(bad)))
    decoded = decode_router_answer(_dump(_env(_dec(), "42")))
    with pytest.raises(FrozenInstanceError):
        setattr(decoded, "answer", "mutated")
    with pytest.raises(TypeError):
        cast("dict[str, object]", decoded.decision)["status"] = "failed"
    assert isinstance(decoded.decision["branches"], tuple)


@requires_engine_app
def test_shared_engine_c5_vectors_decode_cleanly_in_c13_envelopes() -> None:
    assert ENGINE_APP.exists()
    path = COMBINE_CONTRACT / "router_record_cases.json"
    records: dict[str, str] = json.loads(path.read_text("utf-8"))["records"]
    for name, raw_record in records.items():
        dec = json.loads(raw_record)
        st = dec["status"]
        if st == "answered":
            env = _env(dec, f"ok:{name}")
        elif st == "abstained":
            reason = _NS if dec["outcome"] == _NS else dec["synthesis"]["reason"]
            env = _env(dec, abstain=reason)
        else:
            parts = [dec["classifier_call"], *dec["branches"], dec["synthesis"]]
            billed = any(p is not None and p.get("possibly_billed", False) for p in parts)
            env = _env(dec, fail={**dec["failure"], "may_have_billed": billed})
        assert decode_router_answer(_dump(env).encode("utf-8")).status == st


def test_private_reader_imports_without_heavy_optional_dependencies() -> None:
    root = str(Path(router_answer_module.__file__).resolve().parents[2])
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); import screamingface._engine.router_answer\n"
        "print(sorted({m.partition('.')[0] for m in sys.modules} & {*sys.argv[2:]}))"
    )
    forbidden = ("pydantic", "tortoise", "litellm", "screamingface_engine")
    cmd = [sys.executable, "-I", "-c", probe, root, *forbidden]
    assert subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip() == "[]"

"""No-I/O executable-carrier inspection (definition-static C9 URL4 leaf, OME-2068).

FEATURE: Inspect executable carriers with provenance and no I/O, matching URL4 runtime semantics.
INVARIANT: Classification adds no Engine/Router policy and permits dynamic URL4.
"""

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import RecordingIOLayer

from url4.core.nodes import RelExpr, StructObject
from url4.core.parser import build
from url4.dag import ExecutionContext, RelUrlNode, StructNode, default_registry, run
from url4.dag.execution_carriers import (
    CarrierProvenance,
    DynamicCall,
    ExecutionCarrierReport,
    InertText,
    MalformedCarrier,
    StaticCall,
    inspect_execution_carriers,
)
from url4.dag.node import Payload
from url4.wire.subrequest import decode_subrequest


def _decoded_intents(fetches: list[str], path: str) -> list[str]:
    intents: list[str] = []
    for target in fetches:
        parts = urlsplit(target)
        if parts.path == path:
            raw_q = parse_qs(parts.query, keep_blank_values=True).get("q", [""])[0]
            _, intent = decode_subrequest(raw_q)
            intents.append(intent)
    return intents


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expr", "expected_intent", "expected_raw_dollar"),
    [
        ("(r:0:/ep?binding=r_1&q=()!'hello')!'$r'", "hello", False),
        ("(a='val', /ep()!'use $a')!'done'", "use val", True),
        ("(a='val', /ep()!'use $1')!'done'", "use val", True),
        ("(a='$b', b='later', /ep()!'$a')!'done'", "$b", True),
        ("(r:0:/ep()!'cost $$5')!'$r'", "cost $5", True),
        ("(r:0:/ep()!'keep $unbound')!'$r'", "keep $unbound", True),
        ("(a='hi \"you\"', /ep()!'{\"k\":\"$a\"}')!'done'", '{"k":"hi \\"you\\""}', True),
        ("(a='{\"x\":[10,20]}', /ep()!'$a.x[1]')!'done'", "20", True),
        (r"""(r:0:/ep()!'{"k":"\\u0024"}')!'$r'""", r'{"k":"\u0024"}', False),
        ("(cfg={a: 'hi', n: 3}, /ep()!'$cfg.a-$cfg.n')!'done'", "hi-3", True),
    ],
    ids=(
        "literal named-sibling positional-slot later-sibling-hidden double-dollar-once "
        "unbound-verbatim json-blob-escape field-path json-unicode-dollar struct-literal"
    ).split(),
)
async def test_static_intent_matches_runtime_substitution_exactly(
    expr: str, expected_intent: str, expected_raw_dollar: bool
) -> None:
    report = inspect_execution_carriers(expr)
    io = RecordingIOLayer()
    await run(expr, io=io)
    assert isinstance(report, ExecutionCarrierReport)
    assert not report.root_malformed
    (call,) = report.static_calls
    assert call.path == "/ep"
    assert call.final_intent == expected_intent
    assert call.has_raw_dollar is expected_raw_dollar
    assert call.provenance.kind == "root"
    assert _decoded_intents(io.fetches, "/ep") == [expected_intent]


def test_params_verbatim_intent_bare_uri_code_pointer_and_ast_parity() -> None:
    expr = (
        "(/ep?binding=r_1&resume=1&rid=x&q=()!'ok', "
        "/fwd()!/code, "
        "/data/plain, "
        "(a='1')!/ops/combine?mode=vote)!'done'"
    )
    from_text = inspect_execution_carriers(expr)
    from_ast = inspect_execution_carriers(build(expr))
    assert [
        (c.path, c.params, c.final_intent, c.verbatim_intent) for c in from_text.static_calls
    ] == [
        ("/ep", (("binding", "r_1"),), "ok", False),
        ("/fwd", (), "/code", True),
        ("/data/plain", (), None, False),
        ("/ops/combine", (("mode", "vote"),), None, False),
    ]
    assert [(c.path, c.params, c.final_intent) for c in from_ast.static_calls] == [
        (c.path, c.params, c.final_intent) for c in from_text.static_calls
    ]


def test_dynamic_code_pointer_classified_dynamic() -> None:
    report = inspect_execution_carriers("(m=/pick()!'x')!/ops/$m")
    assert [c.path for c in report.static_calls] == ["/pick"]
    (call,) = report.dynamic_calls
    assert (call.path, call.cause) == (None, "dynamic_code_pointer")


def test_source_order_multiplicity_and_shared_binding_dedup() -> None:
    repeated = inspect_execution_carriers("(/a()!'1', /b()!'2', /a()!'1')!'done'")
    calls = [(c.path, c.final_intent) for c in repeated.static_calls]
    assert calls == [("/a", "1"), ("/b", "2"), ("/a", "1")]
    shared = inspect_execution_carriers("(x=/fetch()!'q', /u1()!'$x', /u2()!'$x')!'done'")
    ordered = [e for e in shared.entries if isinstance(e, (StaticCall, DynamicCall))]
    assert [(type(e), e.path) for e in ordered] == [
        (StaticCall, "/fetch"),
        (DynamicCall, "/u1"),
        (DynamicCall, "/u2"),
    ]
    sub = inspect_execution_carriers("(/outer()!/inner()!'x')!'done'")
    found = [(type(e), e.path) for e in sub.entries if isinstance(e, (StaticCall, DynamicCall))]
    assert found == [(StaticCall, "/inner"), (DynamicCall, "/outer")]
    assert sub.dynamic_calls[0].cause == "dynamic_intent"


def test_local_call_context_distinguishes_source_list_holdings_and_prose() -> None:
    src_ctx = inspect_execution_carriers(
        "(/outer(a=/ctx_call()!'1', b=(/ctx_def()!'2')!'ok')!'main')!'done'"
    )
    assert [(c.path, c.provenance.kind) for c in src_ctx.static_calls] == [
        ("/ctx_call", "call_context"),
        ("/ctx_def", "deferred_group"),
        ("/outer", "root"),
    ]
    assert "call_context" in src_ctx.static_calls[1].provenance.trail
    holdings = inspect_execution_carriers("(/outer(@, /inside()!'1')!'main')!'done'")
    assert [c.path for c in holdings.static_calls] == ["/outer"]
    assert any(
        i.reason == "holdings_context" and i.provenance.kind == "call_context"
        for i in holdings.inert_texts
    )
    prose = inspect_execution_carriers("(/outer(note: see (/fake()!'1')!done)!'main')!'done'")
    assert [c.path for c in prose.static_calls] == ["/outer"]
    assert any(
        i.reason == "prose_context" and i.provenance.kind == "call_context"
        for i in prose.inert_texts
    )


def test_deferred_group_propagates_static_values_and_sees_outer_scope() -> None:
    expr = "(k='v', inner=(x:0:'$k')!'$x', /ep()!'$inner', d=(/in_def()!'$k')!'ok')!'done'"
    report = inspect_execution_carriers(expr)
    (c,) = report.static_calls
    assert (c.path, c.final_intent, c.provenance.kind) == ("/in_def", "v", "deferred_group")
    assert [(c.path, c.cause) for c in report.dynamic_calls] == [("/ep", "dynamic_intent")]


def test_guards_fanout_and_broadcast_preserve_calls_and_order() -> None:
    guarded = inspect_execution_carriers("(/g()!'hi';optional;retry=1)!'done'")
    assert [c.path for c in guarded.static_calls] == ["/g"]
    fanout = inspect_execution_carriers("(/m1()!'a', /m2()!'b')!/red()!'c'")
    assert [c.path for c in fanout.static_calls] == ["/m1", "/m2", "/red"]
    broadcast = inspect_execution_carriers("(/b1()!'x', /b2()!'y')!*'/merge'")
    assert [c.path for c in broadcast.static_calls] == ["/b1", "/b2"]
    tail = inspect_execution_carriers("(a='1', /src()!'x')!/after()!'$a'")
    assert [(c.path, c.final_intent) for c in tail.static_calls] == [("/src", "x"), ("/after", "1")]


def test_iteration_body_intent_and_reducer_provenance_and_order() -> None:
    expr = "(/items()!'get'*(/step()!'static', /row()!'$item')!/row_int()!'ok')!/agg(all)!'agg'"
    report = inspect_execution_carriers(expr)
    calls = [e for e in report.entries if isinstance(e, (StaticCall, DynamicCall))]
    assert [(type(c), c.path, c.provenance.kind) for c in calls] == [
        (StaticCall, "/items", "root"),
        (StaticCall, "/step", "iteration_body"),
        (DynamicCall, "/row", "iteration_body"),
        (StaticCall, "/row_int", "iteration_intent"),
        (DynamicCall, "/agg", "iteration_reducer"),
    ]
    assert report.dynamic_calls[0].cause == "dynamic_intent"
    assert report.dynamic_calls[1].cause == "iteration_rows"


def test_iteration_counts_once_for_empty_and_multi_row_and_shadows_item() -> None:
    multi = inspect_execution_carriers("(('a', 'b', 'c')*(/step()!'ok')!'$1')!/ops/reduce?k=1")
    assert [(c.path, c.provenance.kind) for c in multi.static_calls] == [
        ("/step", "iteration_body"),
        ("/ops/reduce", "iteration_reducer"),
    ]
    zero = inspect_execution_carriers("(xs='[]', $xs*(/decl()!'static')!'$1')!'done'")
    assert [(c.path, c.provenance.kind) for c in zero.static_calls] == [("/decl", "iteration_body")]
    expr = "(item='outer', xs='[\"a\"]', $xs*(/ep()!'$item')!'$1')!'done'"
    shadow = inspect_execution_carriers(expr)
    assert shadow.static_calls == ()
    (call,) = shadow.dynamic_calls
    assert call.path == "/ep"
    prose_red = inspect_execution_carriers(
        "(xs='[\"a\"]', ($xs*(/step()!'ok')!'$1')!'summarize')!'done'"
    )
    assert [c.path for c in prose_red.static_calls] == ["/step"]
    assert any(
        i.reason == "non_call_reducer" and i.provenance.kind == "iteration_reducer"
        for i in prose_red.inert_texts
    )


def test_nested_evaluator_recursion_dedups_shared_alias_but_keeps_distinct_literals() -> None:
    alias_expr = (
        "(cand='(/inner?binding=r_1&q=()!\\'ok\\')!\\'done\\'', "
        "alias='$cand', "
        "/eval(a=1)!'$cand', "
        "/eval(a=2)!'$alias')!'top'"
    )
    report = inspect_execution_carriers(alias_expr, evaluator_routes={"/eval"})
    assert [
        (c.path, c.provenance.kind, c.provenance.evaluator_path) for c in report.static_calls
    ] == [
        ("/eval", "root", None),
        ("/inner", "nested_evaluator", "/eval"),
        ("/eval", "root", None),
    ]
    assert report.static_calls[1].params == (("binding", "r_1"),)
    assert not any("inner" in i.text for i in report.inert_texts)
    distinct_expr = (
        "(/eval()!'(/inner()!\\'1\\')!\\'d\\'', /eval()!'(/inner()!\\'2\\')!\\'d\\'')!'top'"
    )
    distinct = inspect_execution_carriers(distinct_expr, evaluator_routes={"/eval"})
    assert [(c.path, c.final_intent, c.provenance.kind) for c in distinct.static_calls] == [
        ("/eval", "(/inner()!'1')!'d'", "root"),
        ("/inner", "1", "nested_evaluator"),
        ("/eval", "(/inner()!'2')!'d'", "root"),
        ("/inner", "2", "nested_evaluator"),
    ]


def test_nested_evaluator_respects_closed_registry_and_dollar_rules() -> None:
    unregistered = inspect_execution_carriers(
        "(/log()!'(/inner()!\\'1\\')!\\'d\\'')!'top'",
        evaluator_routes={"/eval"},
    )
    assert [c.path for c in unregistered.static_calls] == ["/log"]
    assert any(i.reason == "non_evaluator_intent" for i in unregistered.inert_texts)
    outer_dollar = inspect_execution_carriers(
        "(/eval()!'(/admit()!\\'{\"k\":\"$$\"}\\')!\\'d\\'')!'top'",
        evaluator_routes={"/eval"},
    )
    nested_admit = [c for c in outer_dollar.static_calls if c.path == "/admit"][0]
    assert nested_admit.final_intent == '{"k":"$"}'
    assert nested_admit.has_raw_dollar is True
    unicode_dollar = inspect_execution_carriers(
        r"""(/eval()!'(/admit()!\'{"k":"\\\\u0024"}\')!\'d\'')!'top'""",
        evaluator_routes={"/eval"},
    )
    nested_clean = [c for c in unicode_dollar.static_calls if c.path == "/admit"][0]
    assert nested_clean.final_intent == r'{"k":"\u0024"}'
    assert nested_clean.has_raw_dollar is False


def test_nested_evaluator_cycle_terminates_cleanly() -> None:
    expr = "(self='(/eval()!\\'$self\\')!\\'d\\'', /eval()!'$self')!'top'"
    report = inspect_execution_carriers(expr, evaluator_routes={"/eval"})
    assert not report.root_malformed
    assert len(report.static_calls) >= 1


def test_runtime_derived_values_classify_dynamic_with_zero_io_and_no_global_refusal() -> None:
    # Router-free dynamic evaluator compatibility (MedXpertQA-shaped runtime commit recipe).
    dynamic_eval = inspect_execution_carriers(
        "(recipe=/planner()!'make', /eval(q='hi')!'$recipe')!'top'",
        evaluator_routes={"/eval"},
    )
    assert not dynamic_eval.root_malformed
    assert [c.path for c in dynamic_eval.static_calls] == ["/planner"]
    (eval_call,) = dynamic_eval.dynamic_calls
    assert (eval_call.path, eval_call.cause) == ("/eval", "dynamic_intent")
    blob = "/blob/sha256/" + "0" * 64
    sources = (
        f"(w=https://example.invalid/data, b={blob}, h=@, "
        "r=url4://peer.invalid/x(/remote_inner()!'a')!'b', "
        "/from_web()!'$w', /from_blob()!'$b', /from_hold()!'$h', "
        "/from_remote()!'$r', /bare/$w)!'done'"
    )
    report = inspect_execution_carriers(sources)
    assert not report.root_malformed
    assert report.static_calls == ()
    assert [(c.path, c.cause) for c in report.dynamic_calls] == [
        ("/from_web", "dynamic_intent"),
        ("/from_blob", "dynamic_intent"),
        ("/from_hold", "dynamic_intent"),
        ("/from_remote", "dynamic_intent"),
        (None, "dynamic_path"),
    ]
    assert not any(c.path == "/remote_inner" for c in report.static_calls)


def test_dynamic_env_and_local_shadowing_work_in_root_and_nested_evaluators() -> None:
    expr = (
        "(/root_dyn()!'$root_in', "
        "/eval()!'(/nested_dyn()!\\'$input\\', "
        "(input=\\'fixed\\', /nested_shadow()!\\'$input\\')!\\'ok\\')!\\'d\\'')!'top'"
    )
    report = inspect_execution_carriers(
        expr,
        evaluator_routes={"/eval": ("input",)},
        dynamic_env=("root_in",),
    )
    assert [(c.path, c.provenance.kind) for c in report.dynamic_calls] == [
        ("/root_dyn", "root"),
        ("/nested_dyn", "nested_evaluator"),
    ]
    (shadowed,) = (c for c in report.static_calls if c.path == "/nested_shadow")
    assert shadowed.final_intent == "fixed"


def test_malformed_root_and_nested_ownership_and_inert_quoted_prose() -> None:
    bad_root = inspect_execution_carriers("((unclosed")
    assert bad_root.root_malformed is True
    assert bad_root.static_calls == bad_root.dynamic_calls == ()
    assert len(bad_root.malformed_carriers) == 1
    assert bad_root.malformed_carriers[0].provenance == CarrierProvenance(
        kind="root", carrier_id="root", trail=("root",)
    )
    bad_nested = inspect_execution_carriers(
        "(/good1()!'a', (x='1')!'y';quorum=majority, /eval()!'((broken', /good2()!'b')!'done'",
        evaluator_routes={"/eval"},
    )
    assert bad_nested.root_malformed is False
    assert [c.path for c in bad_nested.static_calls] == ["/good1", "/eval", "/good2"]
    assert [m.provenance.kind for m in bad_nested.malformed_carriers] == [
        "deferred_group",
        "nested_evaluator",
    ]
    bad_iter = inspect_execution_carriers(
        "(xs='[\"a\"]', $xs*(/bad(ctx))!'ok', /good()!'ok')!'done'"
    )
    assert bad_iter.root_malformed is False
    assert [m.provenance.kind for m in bad_iter.malformed_carriers] == ["iteration_body"]
    assert [c.path for c in bad_iter.static_calls] == ["/good"]
    bad_reducer = inspect_execution_carriers("(('a')*(/ok()!'1')!'$1')!/red(all)")
    assert [m.provenance.kind for m in bad_reducer.malformed_carriers] == ["iteration_reducer"]
    assert [c.path for c in bad_reducer.static_calls] == ["/ok"]
    inert = inspect_execution_carriers("('(/fake()!\\'x\\')!\\'y\\'')!'done'")
    assert inert.static_calls == inert.dynamic_calls == inert.malformed_carriers == ()
    assert any(
        isinstance(i, InertText) and i.reason == "quoted_text" and "/fake" in i.text
        for i in inert.inert_texts
    )
    assert all(
        isinstance(e, (StaticCall, DynamicCall, MalformedCarrier, InertText)) for e in inert.entries
    )


def test_pure_nodes_rds_errors_static_env_and_per_route_evaluator_dedup() -> None:
    # Struct with dynamic outer env, bad expand, and RDS field-path error classify dynamic.
    dyn_struct = inspect_execution_carriers(
        "(s={k: '$dyn'}, /a()!'$s', b='not-json';expand, /b()!'$b')!'done'", dynamic_env=("dyn",)
    )
    assert [(c.path, c.cause) for c in dyn_struct.dynamic_calls] == [
        ("/a", "dynamic_intent"),
        ("/b", "dynamic_intent"),
    ]
    rds_err = inspect_execution_carriers("(x='plain', /a()!'$x.missing')!/ops/code")
    assert [(c.path, c.cause) for c in rds_err.dynamic_calls] == [("/a", "dynamic_intent")]
    assert [c.path for c in rds_err.static_calls] == ["/ops/code"]
    # Static env, deferred group with env, computed remote intent, and BarrierNode.
    joined = inspect_execution_carriers(
        "(u=/first()!'1', j=('$env_k', 'z')!'$1-$2', "
        "r=url4://peer.invalid/p()!/local_int()!'hi', /ep()!'$j')!/fin()!'end'",
        env={"env_k": "ok"},
    )
    calls = [(c.path, c.final_intent) for c in joined.static_calls]
    assert calls == [("/first", "1"), ("/local_int", "hi"), ("/fin", "end")]
    assert [(c.path, c.cause) for c in joined.dynamic_calls] == [("/ep", "dynamic_intent")]
    # Shared alias expanded under two evaluator routes with different dynamic_env sets stays sound.
    per_route = inspect_execution_carriers(
        "(sub='(/leaf()!\\'$input\\')!\\'d\\'', /ev_dyn()!'$sub', /ev_lit()!'$sub')!'top'",
        evaluator_routes={"/ev_dyn": ("input",), "/ev_lit": ()},
    )
    assert [(c.path, c.provenance.evaluator_path) for c in per_route.dynamic_calls] == [
        ("/leaf", "/ev_dyn")
    ]
    assert [
        (c.path, c.final_intent, c.provenance.evaluator_path)
        for c in per_route.static_calls
        if c.path == "/leaf"
    ] == [("/leaf", "$input", "/ev_lit")]
    # $item outside a map never resolves to a sibling named `item` or steals its inert origin.
    outer_item = inspect_execution_carriers(
        "(item='(/leaf()!\\'a\\')!\\'d\\'', /eval()!'$item')!'top'", evaluator_routes={"/eval"}
    )
    assert [(c.path, c.final_intent) for c in outer_item.static_calls] == [("/eval", "$item")]
    assert any("/leaf" in i.text for i in outer_item.inert_texts)


@pytest.mark.asyncio
async def test_process_hook_output_is_dynamic_but_dependencies_are_inspected() -> None:
    expr = (
        "(recipe=('source')!'make', other=(s:0:/seed()!'a')!/prompt()!'b', "
        "/eval()!'$recipe', /use()!'$other')!'top'"
    )
    chosen = "(/runtime()!'chosen')!'done'"

    async def process(_sources: str, intent: str | None, _scope: object) -> str:
        return chosen if intent == "make" else intent or ""

    default, custom = RecordingIOLayer(), RecordingIOLayer()
    await run(expr, io=default)
    await run(expr, io=custom, process=process)
    assert _decoded_intents(default.fetches, "/eval") == ["make\n\nsource"]
    assert _decoded_intents(custom.fetches, "/eval") == [chosen]
    report = inspect_execution_carriers(expr, evaluator_routes={"/eval"})
    assert [c.path for c in report.static_calls] == ["/seed", "/prompt"]
    assert [c.final_intent for c in report.static_calls] == ["a", "b"]
    assert [c.path for c in report.dynamic_calls] == ["/eval", "/use"]
    assert {c.cause for c in report.dynamic_calls} == {"dynamic_intent"}


def test_custom_pure_node_subclass_is_never_resolved() -> None:
    resolved: list[str] = []

    class CustomStruct(StructNode):
        async def resolve(self, inputs: Mapping[str, Payload], ctx: ExecutionContext) -> Payload:
            resolved.append(self.raw)
            return "runtime output"

    expr = "(s={k: 'literal'}, /eval()!'$s')!'done'"
    registry = default_registry()
    registry.register(StructObject, lambda *_: CustomStruct("{k: 'literal'}"))
    literal = inspect_execution_carriers(expr, registry=registry, evaluator_routes={"/eval"})
    child = CustomStruct("{}", {"declared": RelUrlNode("/dependency")})
    registry.register(StructObject, lambda *_: child)
    dependent = inspect_execution_carriers(expr, registry=registry, evaluator_routes={"/eval"})
    assert not resolved
    assert literal.static_calls == ()
    assert [c.path for c in dependent.static_calls] == ["/dependency"]
    for report in (literal, dependent):
        got = [(c.path, c.cause) for c in report.dynamic_calls]
        assert got == [(None, "custom_node"), ("/eval", "dynamic_intent")]


@pytest.mark.parametrize("name", ["RelUrlNode", "CustomCall"])
def test_custom_call_is_path_free(name: str) -> None:
    resolve = AsyncMock(side_effect=AssertionError("custom resolver ran"))
    cls = type(name, (RelUrlNode,), {"resolve": resolve, "__module__": RelUrlNode.__module__})
    registry = default_registry()
    registry.register(RelExpr, lambda *_: cls("/hidden", deps={"edge": RelUrlNode("/declared")}))
    report = inspect_execution_carriers("(/call()!'run')!'done'", registry=registry)
    resolve.assert_not_called()
    assert [c.path for c in report.static_calls] == ["/declared"]
    (call,) = report.dynamic_calls
    assert (call.path, call.cause, call.provenance.kind) == (None, "custom_node", "root")

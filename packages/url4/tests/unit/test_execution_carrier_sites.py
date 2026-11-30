"""Authored coordinates identify positions independently of traversal observations."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest

from url4.core.nodes import Node
from url4.core.parser import build
from url4.dag import compiler
from url4.dag import execution_carriers as carriers
from url4.dag import nodes as dn
from url4.dag.execution_carriers import DynamicCall, StaticCall, inspect_execution_carriers
from url4.dag.node import DagNode
from url4.wire.subrequest import quote_prompt as quote


def call_sites(
    text: str | Node,
    routes: Mapping[str, Collection[str]] | Collection[str] = (),
    *,
    path: str = "/admit",
) -> list[StaticCall | DynamicCall]:
    report = inspect_execution_carriers(text, evaluator_routes=routes, include_authored_sites=True)
    found = [
        entry
        for entry in report.entries
        if isinstance(entry, StaticCall | DynamicCall) and entry.path == path
    ]
    assert found and all(entry.authored_site is not None for entry in found)
    return found


@pytest.mark.parametrize(
    ("fragment", "path"),
    [
        ("/admit()!'{}'", "/admit"),
        ("(/admit()!'{}', /admit()!'{}')!'done'", "/admit"),
        ("(wrapped=(/admit()!'{}')!'done')!'outer'", "/admit"),
        ("(/holder(a=/admit()!'{}')!'ctx')!'outer'", "/admit"),
        ("(xs='[]', $xs*(/admit()!'{}')!'$1')!'outer'", "/admit"),
        ("(/admit()!'{}';optional)!'outer'", "/admit"),
        ("(/admit)!'outer'", "/admit"),
        ("(a='1')!/admit", "/admit"),
    ],
)
def test_forwarded_positions_survive_both_routes(fragment: str, path: str) -> None:
    # Each binding interpolation must leave references in the authored carrier text alone.
    text = quote(fragment.replace("$", "$$"))
    root = f"(r={text}, alias='$r', /left()!'$alias', /right()!'$r')!'done'"
    calls = call_sites(root, ("/left", "/right"), path=path)
    first = [c.authored_site for c in calls if c.provenance.evaluator_path == "/left"]
    second = [c.authored_site for c in calls if c.provenance.evaluator_path == "/right"]
    assert first == second and len(first) == len(set(first))
    assert first and len(first) == (2 if fragment.count("/admit") == 2 else 1)
    assert [c.authored_site for c in calls] == [
        c.authored_site for c in call_sites(root, ("/right", "/left"), path=path)
    ]


def test_equal_literal_copies_and_shared_references() -> None:
    recipe = quote("/admit()!'{}'")
    root = f"(a={recipe}, b={recipe}, /eval()!'$a', /eval()!'$a', /eval()!'$b')!'done'"
    calls = call_sites(root, ("/eval",))
    assert len({call.authored_site for call in calls}) == 2


def test_linked_named_source_keeps_its_origin() -> None:
    recipe = quote("/admit()!'{}'")
    root = f"(recipe:0:{recipe}, /left()!'$recipe', /right()!'$recipe')!'done'"
    first, second = call_sites(root, ("/left", "/right"))
    assert first.authored_site == second.authored_site


def test_different_evaluator_profiles_keep_static_and_dynamic_observations() -> None:
    body = "(x=/probe()!'$input', /admit()!'$input', /admit()!'fixed')!'done'"
    root = f"(a={quote(body.replace('$', '$$'))}, /left()!'$a', /right()!'$a')!'done'"
    calls = call_sites(root, {"/left": ("input",), "/right": ()})
    assert [type(c) for c in calls] == [DynamicCall, StaticCall, StaticCall, StaticCall]
    assert [c.authored_site for c in calls[:2]] == [c.authored_site for c in calls[2:]]
    assert calls[0].authored_site != calls[1].authored_site


@pytest.mark.parametrize(
    ("text", "path", "kind"),
    [
        ("/admit()!'{}'", "/admit", "local_expression"),
        ("(/admit)!'done'", "/admit", "local_read"),
        ("(a='1')!/admit", "/admit", "code_pointer"),
        ("(/items()!'get'*(/step()!'x')!'$1')!/agg(all)!'agg'", "/agg", "iteration_reducer"),
    ],
)
def test_dispatch_kind_is_not_inferred_from_route_spelling(text: str, path: str, kind: str) -> None:
    (call,) = call_sites(text, path=path)
    assert call.dispatch_kind == kind


@pytest.mark.parametrize("same_name", [False, True])
@pytest.mark.parametrize(
    "parent",
    [
        dn.RelUrlNode,
        dn.GuardNode,
        dn.LazyExprNode,
        dn.MapNode,
        dn.CodeCallNode,
        dn.ReduceNode,
        object,
    ],
)
def test_opaque_node_only_attests_its_declared_edges(monkeypatch, parent: type, same_name: bool):
    resolve = AsyncMock(side_effect=AssertionError("resolve"))
    children = Mock(side_effect=AssertionError("children"))
    name = parent.__name__ if same_name else "UserCarrier"
    cls = type(name, (parent,), {"resolve": resolve, "children": children})
    custom = object.__new__(cls)
    custom.deps = {"declared": dn.RelUrlNode("/known")}
    edge = cast(DagNode, custom)
    root = dn.GatherNode(deps={"src:0": edge, "src:1": edge})
    monkeypatch.setattr(compiler, "compile_expression", lambda *a, **kw: SimpleNamespace(sink=root))
    report = inspect_execution_carriers("fixture", include_authored_sites=True)
    known, opaque = report.entries
    assert isinstance(known, StaticCall) and known.path == "/known"
    assert known.authored_site is not None
    assert isinstance(opaque, DynamicCall) and opaque.path is None
    assert opaque.dispatch_kind == "opaque" and opaque.authored_site is None
    resolve.assert_not_called()
    children.assert_not_called()


def test_opt_in_preserves_legacy_observation_values() -> None:
    text = "(/eval()!'(broken', /log()!'text', /admit()!'{}')!'done'"
    regular = inspect_execution_carriers(text, evaluator_routes={"/eval"})
    opt_in = inspect_execution_carriers(
        text, evaluator_routes={"/eval"}, include_authored_sites=True
    )
    assert regular == opt_in and repr(regular) == repr(opt_in)
    assert len(opt_in.malformed_carriers) == 1
    assert regular.static_calls[-1].authored_site is None
    assert regular.static_calls[-1].dispatch_kind is None
    old = StaticCall("/admit", (), "{}", regular.static_calls[-1].provenance, "{}", False, False)
    assert old == regular.static_calls[-1]
    assert replace(old) == old
    args = "path params final_intent provenance raw_intent verbatim_intent has_raw_dollar"
    assert StaticCall.__match_args__ == tuple(args.split())
    assert inspect_execution_carriers("(", include_authored_sites=True).root_malformed


@pytest.mark.parametrize("ast", [False, True])
def test_repeat_scans_are_stable_within_input_mode(ast: bool) -> None:
    src = "(/admit()!'{}', /admit()!'{}')!'done'"
    root = build(src) if ast else src
    first = [x.authored_site for x in call_sites(root)]
    assert first == [x.authored_site for x in call_sites(root)]


@pytest.mark.parametrize("edge", ["bind:x", "pos:1", "wait:0"])
def test_earlier_reference_does_not_own_a_later_source(
    monkeypatch: pytest.MonkeyPatch, edge: str
) -> None:
    owned = dn.RelUrlNode("/owned")
    reference = dn.BarrierNode(deps={"inner": dn.TextNode("unused"), edge: owned})
    owner = dn.BindingNode("x", "=", deps={"value": owned})
    root = dn.GatherNode(deps={"src:0": reference, "src:1": owner})
    monkeypatch.setattr(compiler, "compile_expression", lambda *a, **kw: SimpleNamespace(sink=root))

    report = inspect_execution_carriers("fixture", include_authored_sites=True)

    (call,) = report.static_calls
    # INVARIANT: the internal coordinate names the source owner, even though evaluation reaches
    # the same call from src:0 first. This assertion pins the index, not a public tuple layout.
    assert call.path == "/owned"
    assert call.authored_site == (("dep", "src:1"), ("dep", "value"))


_PROFILES = {
    "/benchmarks/candidate": ("input",),
    "/ensemble/router/v1/answer": ("input",),
    "/ensemble/corrective/v1/member": ("_sf_recipe_input",),
    "/ensemble/corrective/v1/role": ("_sf_recipe_input",),
}


@pytest.mark.parametrize("chat_input", [False, True])
@pytest.mark.parametrize("route_pair", [(0, 1), (2, 3), (1, 2)])
@pytest.mark.parametrize("shape", ["call", "deferred", "iteration"])
def test_closed_profiles_share_one_image(shape, route_pair, chat_input) -> None:
    path = "/ensemble/router/v1/admit"
    leaf = f"{path}?binding=router_1&q=({{input: '$input'}})!'{{}}'"
    fragments = {
        "call": leaf,
        "deferred": f"(sub=({leaf})!'$1')!'tail'",
        "iteration": f"(xs='[]', $xs*({leaf})!'$1')!'done'",
    }
    fragment = quote(fragments[shape].replace("$", "$$"))
    routes = tuple(_PROFILES)
    left, right = (routes[i] for i in route_pair)
    root = f"(a={fragment}, {left}()!'$a', {right}()!'$a')!'done'"
    report = inspect_execution_carriers(
        root,
        evaluator_routes=_PROFILES,
        dynamic_env=("input",) if chat_input else (),
        include_authored_sites=True,
    )
    first, second = (call for call in report.static_calls if call.path == path)
    assert first.authored_site == second.authored_site and first.authored_site is not None


def test_different_images_retain_observations_without_asserting_correspondence(monkeypatch) -> None:
    original = carriers.interp

    def different_images(template, scope, strict=False):
        if template == "@fixture":
            return "(/before()!'x', /admit()!'{}')!'done'" if scope else "/admit()!'{}'"
        return original(template, scope, strict)

    monkeypatch.setattr(carriers, "interp", different_images)
    nested = quote("(b='@fixture', /leaf_eval()!'$b')!'done'")
    root = f"(a={nested}, /left()!'$a', /right()!'$a')!'done'"
    report = inspect_execution_carriers(
        root,
        evaluator_routes={"/left": ("input",), "/right": (), "/leaf_eval": ()},
        include_authored_sites=True,
    )
    first, second = (c for c in report.static_calls if c.path == "/admit")
    assert first.authored_site is None and second.authored_site is None
    assert first.dispatch_kind == second.dispatch_kind == "local_expression"

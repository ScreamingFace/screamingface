"""C9 declaration identity and the run-local membership lease."""

from __future__ import annotations

import asyncio
import json
from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from screamingface_engine.router_definition import MAX_ROUTERS, canonical, definition_revision
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_definition_set import (
    CallObservation,
    DispatchKind,
    bind_declarations,
    current_manifest,
    freeze_declarations,
    require_member,
)
from screamingface_engine.world.router_spec import DEFINITION_INVALID
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE


def _intent(definition: object | None = None, **extra: object) -> str:
    body: dict[str, object] = dict(extra)
    if definition is not None:
        body["definition"] = definition
    return json.dumps(body, separators=(",", ":"), ensure_ascii=True)


def _call(
    *,
    site: object | None = (("dep", "call:0"),),
    binding: str = "router_1",
    intent: str | None = None,
    params: tuple[tuple[str, str], ...] | None = None,
    path: str | None = ROUTER_ADMIT_ROUTE,
    dispatch: DispatchKind | None = "local_expression",
    dynamic: bool = False,
    raw: str | None = None,
    raw_dollar: bool = False,
) -> CallObservation:
    final = (
        None
        if dynamic and intent is None
        else (_intent({"answer": 1}) if intent is None else intent)
    )
    return CallObservation(
        site=site,
        path=path,
        params=(("binding", binding),) if params is None else params,
        final_intent=final,
        raw_intent=final if raw is None else raw,
        has_raw_dollar=raw_dollar,
        dispatch_kind=dispatch,
        dynamic=dynamic,
    )


def _invalid(call: CallObservation | tuple[CallObservation, ...]) -> RunnerRequestError:
    calls = (call,) if isinstance(call, CallObservation) else call
    with pytest.raises(RunnerRequestError) as caught:
        freeze_declarations(calls)
    assert caught.value.code == DEFINITION_INVALID and caught.value.permanent
    return caught.value


def test_one_authored_site_collapses_repeated_observations() -> None:
    definition = {"candidates": [{"model": "m"}], "policy": {"select": "one"}}
    intent = _intent(definition)
    declarations = freeze_declarations((_call(intent=intent), _call(intent=intent)))

    assert len(declarations) == 1
    declaration = declarations["router_1"]
    assert declaration.exact_intent == intent.encode()
    assert declaration.canonical_definition == canonical(definition)
    assert declaration.revision == definition_revision(definition)
    assert declarations.manifest == (("router_1", definition_revision(definition)),)


def test_distinct_sites_with_one_binding_refuse_even_when_bytes_match() -> None:
    _invalid((_call(site=(("dep", "call:0"),)), _call(site=(("dep", "call:1"),))))


def test_manifest_is_lexical_and_definition_mapping_is_immutable() -> None:
    calls = (
        _call(site=(("dep", "a"),), binding="router_2", intent=_intent({"v": 2})),
        _call(site=(("dep", "b"),), binding="router_10", intent=_intent({"v": 10})),
    )
    declarations = freeze_declarations(calls)

    assert [row[0] for row in declarations.manifest] == ["router_10", "router_2"]
    mutable = cast(dict[str, Any], declarations.by_binding)
    with pytest.raises(TypeError):
        mutable["router_3"] = declarations["router_2"]
    with pytest.raises(FrozenInstanceError):
        setattr(declarations["router_2"], "revision", "changed")


def test_unreadable_envelope_remains_an_intent_only_member() -> None:
    declarations = freeze_declarations((_call(intent="not json"),))

    assert declarations["router_1"].exact_intent == b"not json"
    assert declarations["router_1"].canonical_definition is None
    assert declarations.manifest == ()


@pytest.mark.parametrize(
    "call",
    [
        _call(site=None),
        _call(dynamic=True),
        _call(raw_dollar=True),
    ],
)
def test_known_unproved_or_dynamic_admit_refuses(call: CallObservation) -> None:
    _invalid(call)


def test_missing_opt_in_dispatch_metadata_is_an_internal_error() -> None:
    with pytest.raises(RuntimeError, match="dispatch metadata"):
        freeze_declarations((_call(dispatch=None),))


@pytest.mark.parametrize("dispatch", ["local_read", "iteration_reducer", "code_pointer", "opaque"])
def test_only_a_local_expression_declares(dispatch: str) -> None:
    assert len(freeze_declarations((_call(dispatch=cast(DispatchKind, dispatch)),))) == 0


@pytest.mark.parametrize(
    "params",
    [
        (),
        (("binding", "router_0"),),
        (("binding", "router_1"), ("binding", "router_2")),
        (("binding", "router_1"), ("extra", "1")),
    ],
)
def test_only_one_strict_literal_binding_can_declare(
    params: tuple[tuple[str, str], ...],
) -> None:
    assert len(freeze_declarations((_call(params=params),))) == 0


def test_an_admit_without_final_intent_does_not_declare() -> None:
    call = _call()
    missing = CallObservation(
        site=call.site,
        path=call.path,
        params=call.params,
        final_intent=None,
        raw_intent=None,
        has_raw_dollar=False,
        dispatch_kind="local_expression",
        dynamic=False,
    )
    assert len(freeze_declarations((missing,))) == 0


def test_non_admit_dynamic_and_opaque_work_is_not_globally_refused() -> None:
    calls = (
        _call(path=None, dynamic=True, site=None),
        _call(path="/custom", dispatch="opaque", dynamic=True, site=None),
    )
    assert len(freeze_declarations(calls)) == 0


def test_raw_dollar_evidence_not_final_text_decides() -> None:
    escaped = _call(intent=_intent({"literal": "$"}), raw='{"literal":"\\u0024"}')
    declarations = freeze_declarations((escaped,))
    assert escaped.final_intent is not None
    assert declarations["router_1"].exact_intent == escaped.final_intent.encode()


def test_a_lone_surrogate_intent_is_a_typed_definition_refusal() -> None:
    _invalid(_call(intent="\ud800"))


def test_the_257th_authored_site_refuses() -> None:
    accepted = tuple(
        _call(site=(("dep", f"call:{i}"),), binding=f"router_{i + 1}") for i in range(MAX_ROUTERS)
    )
    assert len(freeze_declarations(accepted)) == MAX_ROUTERS
    _invalid((*accepted, _call(site=(("dep", "overflow"),), binding="router_257")))


def test_component_calls_have_no_lease_but_an_active_empty_lease_denies() -> None:
    require_member("router_1", "anything")
    with bind_declarations(freeze_declarations(())):
        _invalid_member("router_1", "anything")


def _invalid_member(binding: str, intent: str) -> RunnerRequestError:
    with pytest.raises(RunnerRequestError) as caught:
        require_member(binding, intent)
    assert caught.value.code == DEFINITION_INVALID and caught.value.permanent
    return caught.value


def test_membership_uses_exact_utf8_bytes_and_the_same_manifest_object() -> None:
    intent = _intent({"unicode": "cafe\u0301"})
    declarations = freeze_declarations((_call(intent=intent),))

    with bind_declarations(declarations):
        assert current_manifest() is declarations.manifest
        require_member("router_1", intent)
        _invalid_member("router_1", intent + " ")
        _invalid_member("router_2", intent)
        _invalid_member("router_1", "\ud800")

    assert current_manifest() is None


@pytest.mark.asyncio
async def test_a_late_child_sees_revocation_and_an_inherited_context_cannot_rebind() -> None:
    intent = _intent({"x": 1})
    declarations = freeze_declarations((_call(intent=intent),))
    proceed = asyncio.Event()

    async def late() -> None:
        await proceed.wait()
        _invalid_member("router_1", intent)
        with pytest.raises(RuntimeError, match="already bound"):
            with bind_declarations(declarations):
                pass

    with bind_declarations(declarations):
        task = asyncio.create_task(late())
        require_member("router_1", intent)
    proceed.set()
    await task


@pytest.mark.asyncio
async def test_concurrent_roots_keep_independent_exact_intents() -> None:
    first = _intent({"root": 1})
    second = _intent({"root": 2})
    ready = asyncio.Barrier(2)

    async def root(intent: str, site: str) -> None:
        declarations = freeze_declarations((_call(intent=intent, site=(("root", site),)),))
        with bind_declarations(declarations):
            await ready.wait()
            require_member("router_1", intent)
            _invalid_member("router_1", first if intent == second else second)

    await asyncio.gather(root(first, "one"), root(second, "two"))


def test_conflicting_observations_of_one_site_refuse() -> None:
    _invalid((_call(), _call(intent=_intent({"answer": 2}))))


def test_a_dynamic_path_observation_cannot_be_hidden_by_a_static_admit_visit() -> None:
    site = (("dep", "shared"),)
    _invalid((_call(site=site, path=None, dynamic=True), _call(site=site)))


def test_terminal_lease_latches_a_recovered_failure_but_not_cancellation() -> None:
    empty = freeze_declarations(())
    with pytest.raises(RunnerRequestError) as terminal:
        with bind_declarations(empty, terminal=True):
            _invalid_member("router_1", "missing")
    assert terminal.value.code == DEFINITION_INVALID

    with pytest.raises(asyncio.CancelledError):
        with bind_declarations(empty, terminal=True):
            _invalid_member("router_1", "missing")
            raise asyncio.CancelledError


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True),
        ({"rows": [1, 2]}, {"rows": [2, 1]}, False),
        ({"value": True}, {"value": 1}, False),
        ({"value": 1}, {"value": 1.0}, False),
        ({"value": -0.0}, {"value": 0.0}, False),
    ],
)
def test_c3_identity_keeps_json_type_and_order_boundaries(
    left: dict[str, object], right: dict[str, object], same: bool
) -> None:
    first = freeze_declarations((_call(intent=_intent(left)),))["router_1"]
    second = freeze_declarations((_call(intent=_intent(right)),))["router_1"]
    assert (first.revision == second.revision) is same


def test_declared_revision_is_not_authority_and_oversized_raw_definition_stays_a_row() -> None:
    definition = {"payload": "x" * 65_537}
    declarations = freeze_declarations(
        (_call(intent=_intent(definition, revision="caller-supplied")),)
    )

    assert declarations["router_1"].revision == definition_revision(definition)
    assert declarations.manifest == (("router_1", definition_revision(definition)),)


@pytest.mark.parametrize("intent", ["{}", '{"definition":null}'])
def test_omitted_or_null_definition_remains_an_intent_only_member(intent: str) -> None:
    declaration = freeze_declarations((_call(intent=intent),))["router_1"]
    assert (declaration.canonical_definition, declaration.revision) == (None, None)

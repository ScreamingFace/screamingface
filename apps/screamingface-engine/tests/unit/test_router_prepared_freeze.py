"""A prepared Router's ``D`` joins the run's declarations only once it is verified (C14, C15).

FEATURE: Router Recipe extension, Unit 6 prepared definition. STORY: as the Engine running a
prepared Router, only a ``D`` the input reader verified, for the binding whose own literal
reference names it, becomes a prepared declaration; ADMIT and the Candidate result then read that
one ``D``.

INVARIANT: ``prepared=True`` comes only from `freeze_prepared`, which takes the reader's verified
`PreparedDefinition` rows and rechecks each against its binding's exact ADMIT intent.
INVARIANT: a refusal freezes nothing: the scanned set is returned unchanged or not at all.
INVARIANT: ``prepared_rows()`` is sorted by binding, decoded afresh, and exactly the frozen
binding, revision and canonical ``D``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

import pytest
from router_ref_support import reference, transport
from router_support import (
    ROUTER,
    admit_step,
    choice_definition,
    envelope,
    fixed_definition,
    router_gateway,
)
from test_candidate_result_contract import _scored_case
from test_router_prepared_result_binding import _builder, _model, _text

from screamingface_engine.router_definition import canonical, definition_revision
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_definition_set import (
    CallObservation,
    Declaration,
    DefinitionSet,
    bind_declarations,
    freeze_declarations,
    freeze_prepared,
)
from screamingface_engine.world.router_prepared_input import (
    InputKind,
    PreparedDefinition,
    resolve_prepared_definitions,
)
from screamingface_engine.world.router_spec import DEFINITION_INVALID
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE


@dataclass
class _Store:
    """A fake C14 store keyed by bare hex digest."""

    rows: dict[str, bytes] = field(default_factory=dict)

    def put(self, definition: dict[str, Any]) -> None:
        data = canonical(definition)
        self.rows[hashlib.sha256(data).hexdigest()] = data

    async def read(self, kind: InputKind, sha256: str) -> bytes | None:
        assert kind == "definition"
        return self.rows.get(sha256)


def _admit(binding: str, intent: str, site: int) -> CallObservation:
    return CallObservation(
        site=(("dep", f"call:{site}"),),
        path=ROUTER_ADMIT_ROUTE,
        params=(("binding", binding),),
        final_intent=intent,
        raw_intent=intent,
        has_raw_dollar=False,
        dispatch_kind="local_expression",
        dynamic=False,
    )


def _ref_intent(definition: dict[str, Any], binding: str) -> str:
    return transport(reference(definition, router=binding))


def _inline_intent(definition: dict[str, Any], binding: str) -> str:
    return json.dumps(envelope(definition, router=binding), separators=(",", ":"))


def _scanned(*sites: tuple[str, str]) -> DefinitionSet:
    return freeze_declarations(
        [_admit(binding, intent, site) for site, (binding, intent) in enumerate(sites)]
    )


async def _verified(*definitions: tuple[str, dict[str, Any]]) -> dict[str, PreparedDefinition]:
    store = _Store()
    references: dict[str, str] = {}
    for binding, definition in definitions:
        store.put(definition)
        references[binding] = reference(definition, router=binding)["definition_ref"]["sha256"]
    return dict(await resolve_prepared_definitions(store, references))


def _row(binding: str, definition: dict[str, Any]) -> dict[str, Any]:
    return {
        "binding": binding,
        "revision": definition_revision(definition),
        "definition": json.loads(canonical(definition)),
    }


# --- only verified rows are prepared ------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_verified_definition_becomes_its_bindings_prepared_declaration() -> None:
    definition = fixed_definition()
    intent = _ref_intent(definition, ROUTER)
    scanned = _scanned((ROUTER, intent))

    frozen = freeze_prepared(scanned, await _verified((ROUTER, definition)))

    declaration = frozen[ROUTER]
    assert declaration.prepared is True
    assert declaration.exact_intent == intent.encode("utf-8")
    assert declaration.canonical_definition == canonical(definition)
    assert declaration.revision == definition_revision(definition)
    assert frozen.manifest == ((ROUTER, definition_revision(definition)),)
    # INVARIANT: the scanned set is a value; freezing builds a new one.
    assert scanned[ROUTER].prepared is False
    assert scanned[ROUTER].canonical_definition is None


@pytest.mark.asyncio
async def test_inline_declarations_stay_unprepared_beside_a_prepared_one() -> None:
    prepared, inline = fixed_definition(), choice_definition()
    scanned = _scanned(
        ("router_2", _ref_intent(prepared, "router_2")),
        ("router_1", _inline_intent(inline, "router_1")),
    )

    frozen = freeze_prepared(scanned, await _verified(("router_2", prepared)))

    assert frozen["router_1"] == scanned["router_1"]
    assert frozen["router_1"].prepared is False
    assert frozen["router_2"].prepared is True
    assert frozen.manifest == (
        ("router_1", definition_revision(inline)),
        ("router_2", definition_revision(prepared)),
    )
    assert frozen.prepared_rows() == [_row("router_2", prepared)]


@pytest.mark.asyncio
async def test_prepared_rows_are_sorted_exact_and_decoded_afresh() -> None:
    first, second = fixed_definition(), choice_definition()
    scanned = _scanned(
        ("router_3", _ref_intent(second, "router_3")),
        ("router_1", _ref_intent(first, "router_1")),
    )
    frozen = freeze_prepared(scanned, await _verified(("router_3", second), ("router_1", first)))

    rows = frozen.prepared_rows()
    assert rows == [_row("router_1", first), _row("router_3", second)]
    rows[0]["definition"]["labels"] = ["tampered"]
    assert frozen.prepared_rows() == [_row("router_1", first), _row("router_3", second)]


@pytest.mark.asyncio
async def test_no_verified_row_keeps_the_scanned_set() -> None:
    definition = fixed_definition()
    scanned = _scanned((ROUTER, _ref_intent(definition, ROUTER)))

    frozen = freeze_prepared(scanned, {})

    assert frozen == scanned
    assert frozen.prepared_rows() == []


async def _refused(scanned: DefinitionSet, verified: dict[str, PreparedDefinition]) -> None:
    with pytest.raises(RunnerRequestError) as caught:
        freeze_prepared(scanned, verified)
    assert (caught.value.code, caught.value.permanent) == (DEFINITION_INVALID, True)


@pytest.mark.asyncio
async def test_a_verified_row_for_an_undeclared_binding_is_refused() -> None:
    definition = fixed_definition()
    scanned = _scanned((ROUTER, _ref_intent(definition, ROUTER)))
    verified = await _verified(("router_2", definition))

    await _refused(scanned, verified)


@pytest.mark.asyncio
async def test_a_verified_row_for_an_inline_declaration_is_refused() -> None:
    definition = fixed_definition()
    scanned = _scanned((ROUTER, _inline_intent(definition, ROUTER)))

    await _refused(scanned, await _verified((ROUTER, definition)))


@pytest.mark.asyncio
async def test_a_verified_row_another_bindings_reference_names_is_refused() -> None:
    # WHY: the reader verified bytes for a digest; only the binding's own intent says it is its D.
    mine, other = fixed_definition(), choice_definition()
    scanned = _scanned((ROUTER, _ref_intent(mine, ROUTER)))

    await _refused(scanned, {ROUTER: (await _verified((ROUTER, other)))[ROUTER]})


@pytest.mark.asyncio
async def test_a_row_filed_under_another_binding_is_refused() -> None:
    definition = fixed_definition()
    scanned = _scanned((ROUTER, _ref_intent(definition, ROUTER)))
    row = (await _verified((ROUTER, definition)))[ROUTER]

    await _refused(scanned, {ROUTER: replace(row, binding="router_2")})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    ["canonical", "revision", "sha256"],
)
async def test_a_row_that_is_not_its_verified_bytes_is_refused(change: str) -> None:
    definition = fixed_definition()
    scanned = _scanned((ROUTER, _ref_intent(definition, ROUTER)))
    row = (await _verified((ROUTER, definition)))[ROUTER]
    other = canonical(choice_definition())
    forged = {
        "canonical": replace(row, canonical=other),
        "revision": replace(row, revision=definition_revision(choice_definition())),
        "sha256": replace(row, sha256="sha256:" + hashlib.sha256(other).hexdigest()),
    }[change]

    await _refused(scanned, {ROUTER: forged})


@pytest.mark.asyncio
async def test_a_malformed_reference_intent_is_refused() -> None:
    # WHY a set the scan never made: the scan refuses this intent first
    # (`test_router_prepared_scan`); the freeze still rechecks every intent it is handed.
    definition = fixed_definition()
    malformed = transport(reference(definition, revision_scheme="other"))
    declared = Declaration(ROUTER, malformed.encode("utf-8"), None, None)
    unscanned = DefinitionSet(MappingProxyType({ROUTER: declared}), ())

    await _refused(unscanned, await _verified((ROUTER, definition)))


# --- ADMIT and the Candidate result read the one frozen D (#2414) ------------------------------


@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
def test_admit_and_the_result_read_the_frozen_d_of_a_verified_row(parked: bool) -> None:
    # WHY synchronous: `admit_step` runs its own event loop.
    definition = fixed_definition()
    intent = _ref_intent(definition, ROUTER)
    verified = asyncio.run(_verified((ROUTER, definition)))
    frozen = freeze_prepared(_scanned((ROUTER, intent)), verified)
    case = _scored_case(operations=[_model()])

    with bind_declarations(frozen, terminal=True):
        accepted = json.loads(admit_step(router_gateway(), intent))["spec"]
        stored = json.loads(_text(_builder(case, parked=parked), parked=parked))

    assert stored["router_definitions"] == [
        {
            "binding": accepted["router"],
            "revision": accepted["revision"],
            "definition": accepted["definition"],
        }
    ]
    assert stored["router_definitions"] == frozen.prepared_rows()

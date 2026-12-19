"""Router ADMIT of a prepared definition: the `router-spec-ref.v1` intent (contracts C2, C3, C16).

FEATURE: Router Recipe extension, Unit 6 prepared definition. STORY: as the Engine admitting a
Router whose `D` was prepared, I rebuild the inline envelope `R` from the run's frozen `D` and
admit exactly what the inline carrier would have sent, so a prepared Router answers like an inline
one and a wrong reference costs nothing.
INVARIANT: the intent is the closed six-key form with the closed three-key `definition_ref`; any
other shape is `router_definition_invalid` before any read. The reference digest is the SHA-256 of
the canonical C3 bytes of the frozen `D`, distinct from the revision, and both are checked. `R` is
measured by its exact UTF-8 bytes (at most 65,536) and passes the one C2/C3 codec, so a named
profile policy stays refused. The accepted `spec` is `R`, never the reference.
WHY `transport` is an oracle of its own (`router_ref_support`): `R` must be the inline carrier's
intent byte for byte, so the test states those bytes instead of trusting the encoder under test.
WHY the lease is built by hand (`router_ref_support.lease`): no prepared source reader is wired
into a run yet; the run's frozen `D` reaches ADMIT only through its declaration lease.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from types import MappingProxyType
from typing import Any

import pytest
from router_ref_support import definition_digest, lease, reference, transport
from router_support import (
    POLICY_EXACT,
    QUESTION,
    ROUTER,
    admit_step,
    choice_definition,
    envelope,
    fixed_definition,
    llm_definition,
    model,
    refusal,
    regex_definition,
    router_gateway,
)
from routing_support import PUBLIC

from screamingface_engine.router_definition import canonical, definition_revision
from screamingface_engine.world.router_definition_set import (
    Declaration,
    DefinitionSet,
    bind_declarations,
)

_INVALID = refusal("router_definition_invalid")
_LIMIT = 65_536


def _prepared(intent: str, frozen: dict[str, Any] | None, **options: bool) -> tuple[str, list[Any]]:
    """ADMIT of ``intent`` under a run lease freezing ``frozen``: its document and Gateway calls."""
    gateway = router_gateway()
    with bind_declarations(lease(intent, frozen, **options), terminal=True):
        document = admit_step(gateway, intent)
    return document, gateway.calls()


def _inline(definition: dict[str, Any]) -> tuple[str, list[Any]]:
    """ADMIT of the inline carrier's intent for ``definition``, with no lease."""
    gateway = router_gateway()
    document = admit_step(gateway, transport(envelope(definition)))
    return document, gateway.calls()


def _escaped() -> dict[str, Any]:
    definition = fixed_definition()
    definition["candidates"][0]["model"]["prompt"] = "Pay $5 or $HOME\x7f now"
    return definition


# --- acceptance: the inline carrier's document --------------------------------------------------


@pytest.mark.parametrize(
    "definition",
    [
        pytest.param(fixed_definition(), id="fixed-scoring"),
        pytest.param(choice_definition(), id="choice-scoring"),
        pytest.param(llm_definition(), id="llm"),
        pytest.param(regex_definition(), id="regex"),
        pytest.param(fixed_definition(default=model(PUBLIC, max_tokens="32")), id="with-default"),
        pytest.param(_escaped(), id="dollar-and-del"),
    ],
)
def test_a_prepared_router_admits_exactly_as_its_inline_carrier(
    definition: dict[str, Any],
) -> None:
    inline, inline_calls = _inline(definition)

    prepared, prepared_calls = _prepared(transport(reference(definition)), definition)

    # INVARIANT (C2, C4): the accepted document is the inline one, byte for byte.
    assert prepared == inline
    spec = json.loads(prepared)["spec"]
    assert spec == envelope(definition)
    assert "definition_ref" not in spec
    assert json.loads(prepared)["input"] == QUESTION
    # INVARIANT: the same metadata preflight, and nothing else, runs for either form.
    assert prepared_calls == inline_calls
    assert prepared_calls


# --- refusal: the closed intent form ------------------------------------------------------------


def _drop(*path: str) -> Callable[[dict[str, Any]], None]:
    def change(document: dict[str, Any]) -> None:
        target = document
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return change


def _set(*path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def change(document: dict[str, Any]) -> None:
        target = document
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return change


def _beside(document: dict[str, Any]) -> None:
    document["definition"] = fixed_definition()


def _instead(document: dict[str, Any]) -> None:
    del document["definition_ref"]
    document["definition"] = fixed_definition()


_HEX = hashlib.sha256(b"x").hexdigest()

_FORM_MUTATIONS = [
    *(
        pytest.param(_drop(key), id=f"missing-{key}")
        for key in ("schema", "router", "revision", "revision_scheme", "calls", "definition_ref")
    ),
    pytest.param(_set("extra", value=None), id="seventh-key"),
    pytest.param(_beside, id="definition-beside-the-reference"),
    pytest.param(_instead, id="definition-instead-of-the-reference"),
    pytest.param(_set("schema", value="screamingface.router-spec.v1"), id="reference-under-v1"),
    pytest.param(_set("schema", value="screamingface.router-spec-ref.v2"), id="other-schema"),
    pytest.param(_set("revision_scheme", value="router-definition-v2"), id="other-scheme"),
    pytest.param(_set("definition_ref", value=None), id="null-reference"),
    *(
        pytest.param(_drop("definition_ref", key), id=f"reference-missing-{key}")
        for key in ("contract", "kind", "sha256")
    ),
    pytest.param(_set("definition_ref", "size_bytes", value=1), id="reference-fourth-key"),
    pytest.param(
        _set("definition_ref", "contract", value="router-input-ref-v2"), id="other-contract"
    ),
    pytest.param(_set("definition_ref", "kind", value="question"), id="kind-question"),
    pytest.param(
        _set("definition_ref", "sha256", value="sha256:" + _HEX.upper()), id="uppercase-digest"
    ),
    pytest.param(_set("definition_ref", "sha256", value="sha256:" + _HEX[:63]), id="63-digits"),
    pytest.param(_set("definition_ref", "sha256", value="sha256:" + _HEX + "0"), id="65-digits"),
    pytest.param(_set("definition_ref", "sha256", value=_HEX), id="no-sha256-prefix"),
    pytest.param(_set("definition_ref", "sha256", value=1), id="digest-not-a-string"),
]


@pytest.mark.parametrize("mutate", _FORM_MUTATIONS)
def test_an_intent_outside_the_closed_reference_form_is_refused_before_any_read(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    definition = fixed_definition()
    document = reference(definition)
    mutate(document)

    # WHY a valid frozen D is leased: only the form can be what refuses.
    refused, gateway_calls = _prepared(transport(document), definition)

    assert json.loads(refused) == _INVALID
    assert gateway_calls == []


# --- refusal: the two digests -------------------------------------------------------------------


def _accented() -> dict[str, Any]:
    definition = fixed_definition()
    definition["candidates"][0]["model"]["prompt"] = "Caf\u00e9 questions"
    return definition


def _transport_digest(definition: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(transport(definition).encode("utf-8")).hexdigest()


@pytest.mark.parametrize(
    ("definition", "digest"),
    [
        pytest.param(
            fixed_definition(),
            definition_digest(fixed_definition(policy=POLICY_EXACT)),
            id="another-d",
        ),
        pytest.param(
            fixed_definition(), definition_revision(fixed_definition()), id="the-revision"
        ),
        pytest.param(_accented(), _transport_digest(_accented()), id="non-canonical-bytes"),
    ],
)
def test_a_reference_digest_other_than_the_frozen_canonical_sha256_is_refused(
    definition: dict[str, Any], digest: str
) -> None:
    document = reference(definition)
    document["definition_ref"]["sha256"] = digest

    refused, gateway_calls = _prepared(transport(document), definition)

    assert json.loads(refused) == _INVALID
    assert gateway_calls == []


def test_a_revision_that_does_not_recompute_from_the_frozen_definition_is_refused() -> None:
    definition = fixed_definition()
    other = definition_revision(fixed_definition(policy=POLICY_EXACT))

    refused, gateway_calls = _prepared(transport(reference(definition, revision=other)), definition)

    assert json.loads(refused) == _INVALID
    assert gateway_calls == []


def test_a_frozen_definition_other_than_the_referenced_one_is_refused() -> None:
    definition = fixed_definition()
    frozen = fixed_definition(policy=POLICY_EXACT)

    refused, gateway_calls = _prepared(transport(reference(definition)), frozen)

    assert json.loads(refused) == _INVALID
    assert gateway_calls == []


# --- refusal: no frozen D -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("frozen", "prepared"),
    [
        pytest.param(None, True, id="prepared-without-d"),
        pytest.param(fixed_definition(), False, id="inline-declaration"),
    ],
)
def test_a_reference_without_a_prepared_frozen_definition_is_refused(
    frozen: dict[str, Any] | None, prepared: bool
) -> None:
    intent = transport(reference(fixed_definition()))

    refused, gateway_calls = _prepared(intent, frozen, prepared=prepared)

    assert json.loads(refused) == _INVALID
    assert gateway_calls == []


def test_a_reference_admitted_outside_any_run_lease_is_refused() -> None:
    gateway = router_gateway()

    refused = admit_step(gateway, transport(reference(fixed_definition())))

    assert json.loads(refused) == _INVALID
    assert gateway.calls() == []


def test_a_reference_to_another_router_binding_is_refused() -> None:
    definition = fixed_definition()

    refused, gateway_calls = _prepared(
        transport(reference(definition, router="router_2")), definition
    )

    assert json.loads(refused) == _INVALID
    assert gateway_calls == []


def test_a_reference_reads_only_the_frozen_definition_of_its_own_binding() -> None:
    # INVARIANT (C14, C15): a D frozen for `router_2` never answers a reference from `router_1`.
    definition = fixed_definition()
    intent = transport(reference(definition))
    revision = definition_revision(definition)
    other = transport(reference(definition, router="router_2")).encode("utf-8")
    leased = DefinitionSet(
        MappingProxyType(
            {
                ROUTER: Declaration(ROUTER, intent.encode("utf-8"), None, None),
                "router_2": Declaration(
                    "router_2", other, canonical(definition), revision, prepared=True
                ),
            }
        ),
        (("router_2", revision),),
    )
    gateway = router_gateway()

    with bind_declarations(leased, terminal=True):
        refused = admit_step(gateway, intent)

    assert json.loads(refused) == _INVALID
    assert gateway.calls() == []


def test_the_named_profile_policy_is_refused_for_a_prepared_router_as_for_an_inline_one() -> None:
    # WHY (C2, C3 V3): the revision of this D is valid, but its policy is for named profiles only.
    definition = fixed_definition(policy={"type": "unique-argmax-v1"})

    inline, inline_calls = _inline(definition)
    prepared, prepared_calls = _prepared(transport(reference(definition)), definition)

    assert json.loads(inline) == _INVALID
    assert prepared == inline
    assert inline_calls == prepared_calls == []


# --- the exact rebuilt size (C16) ---------------------------------------------------------------


def _sized(total: int, tail: str = "") -> dict[str, Any]:
    """A D whose inline intent ``R`` is ``total`` UTF-8 bytes; its prompt ends in ``tail``."""

    def definition(padding: int) -> dict[str, Any]:
        value = fixed_definition()
        value["candidates"][0]["model"]["prompt"] = "a" * padding + tail
        return value

    def size(padding: int) -> int:
        return len(transport(envelope(definition(padding))).encode("utf-8"))

    padded = definition(total - size(0))
    assert size(total - size(0)) == total
    return padded


@pytest.mark.parametrize(
    ("definition", "admitted"),
    [
        pytest.param(_sized(_LIMIT), True, id="ascii-at-the-bound"),
        pytest.param(_sized(_LIMIT + 1), False, id="ascii-one-over"),
        pytest.param(_sized(_LIMIT, "$"), True, id="escaped-dollar-at-the-bound"),
        # WHY: unescaped, this R would be 65,532 bytes; the carrier writes `$` as six bytes.
        pytest.param(_sized(_LIMIT + 1, "$"), False, id="escaped-dollar-one-over"),
        pytest.param(_sized(_LIMIT, "\x7f"), True, id="escaped-del-at-the-bound"),
        # WHY: unescaped, this R would be 65,532 bytes; the carrier writes DEL as six bytes.
        pytest.param(_sized(_LIMIT + 1, "\x7f"), False, id="escaped-del-one-over"),
        # WHY: the carrier writes UTF-8 raw; a `\u00e9` escape would push this R four bytes over.
        pytest.param(_sized(_LIMIT, "\u00e9"), True, id="raw-two-byte-character-at-the-bound"),
        # WHY: 65,536 characters but 65,537 bytes; counting characters would admit it.
        pytest.param(_sized(_LIMIT + 1, "\u00e9"), False, id="two-byte-character-one-over"),
    ],
)
def test_the_rebuilt_envelope_is_bounded_by_its_exact_utf8_bytes(
    definition: dict[str, Any], admitted: bool
) -> None:
    # INVARIANT (C16): the canonical D fits its own bound, so only R's bound can refuse.
    assert len(canonical(definition)) <= _LIMIT

    document, gateway_calls = _prepared(transport(reference(definition)), definition)

    if admitted:
        assert json.loads(document)["spec"] == envelope(definition)
        assert gateway_calls
    else:
        assert json.loads(document) == _INVALID
        assert gateway_calls == []


def test_the_size_oracle_counts_the_characters_and_bytes_it_claims() -> None:
    # WHY: the two-byte case only falsifies a character count if R really has 65,536 characters.
    rebuilt = transport(envelope(_sized(_LIMIT + 1, "\u00e9")))

    assert len(rebuilt) == _LIMIT
    assert len(rebuilt.encode("utf-8")) == _LIMIT + 1

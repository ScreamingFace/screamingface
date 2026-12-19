"""The run's static scan reads a prepared Router's literal reference with the one strict parser.

FEATURE: Router Recipe extension, Unit 6 prepared definition (C2, C14). STORY: as the Engine
scanning a run that names its Router ``D`` by digest, a reference that claims the closed form but
breaks it, or that names another binding, refuses the whole run before any input is read; it never
falls back to an inline intent that ADMIT would refuse later.

INVARIANT: the scan and ADMIT read a reference through `definition_reference`, so a reference one
accepts is the reference the other accepts.
INVARIANT: only a reference is held to its site binding here; an inline envelope naming another
Router is still ADMIT's own refusal, as before.
INVARIANT: `prepared_references` lists exactly the scanned references, by binding, and nothing an
inline declaration carries.
"""

from __future__ import annotations

import json
from types import MappingProxyType
from typing import Any

import pytest
from router_ref_support import REF_SCHEMA, reference, transport
from router_support import ROUTER, choice_definition, fixed_definition
from test_router_prepared_freeze import _admit, _inline_intent, _ref_intent

from screamingface_engine.router_definition import definition_revision
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_definition_set import (
    freeze_declarations,
    prepared_references,
)
from screamingface_engine.world.router_spec import (
    DEFINITION_INVALID,
    MAX_SPEC_BYTES,
    RouterSpecError,
    parse_router_spec,
)
from screamingface_engine.world.router_spec_ref import (
    RouterSpecRef,
    definition_reference,
    inline_router_spec,
)

_HEX = "ab" * 32


def _broken(**changes: Any) -> str:
    document = reference(fixed_definition())
    for key, value in changes.items():
        if value is _DROP:
            del document[key]
        else:
            document[key] = value
    return transport(document)


_DROP = object()
_REF = reference(fixed_definition())["definition_ref"]


@pytest.mark.parametrize(
    "intent",
    [
        pytest.param(_broken(extra=1), id="seventh-key"),
        pytest.param(_broken(definition_ref=_DROP), id="no-reference"),
        pytest.param(_broken(revision_scheme="other"), id="other-scheme"),
        pytest.param(_broken(definition_ref={**_REF, "kind": "question"}), id="kind-question"),
        pytest.param(
            _broken(definition_ref={**_REF, "sha256": "sha256:" + _HEX.upper()}), id="upper-hex"
        ),
        pytest.param(_broken(definition_ref={**_REF, "sha256": _HEX}), id="no-prefix"),
        pytest.param(_broken(definition_ref={**_REF, "size_bytes": 1}), id="fourth-ref-key"),
        pytest.param(_broken(router="Router 1"), id="malformed-router"),
    ],
)
def test_a_malformed_claimed_reference_refuses_the_scan(intent: str) -> None:
    # WHY refused here: falling back to an inline intent would start the run and fail it at ADMIT.
    with pytest.raises(RunnerRequestError) as caught:
        freeze_declarations((_admit(ROUTER, intent, 1),))
    assert (caught.value.code, caught.value.permanent) == (DEFINITION_INVALID, True)


def test_a_reference_naming_another_binding_refuses_the_scan() -> None:
    intent = _ref_intent(fixed_definition(), "router_2")
    with pytest.raises(RunnerRequestError) as caught:
        freeze_declarations((_admit(ROUTER, intent, 1),))
    assert caught.value.code == DEFINITION_INVALID


def test_one_bad_reference_refuses_the_run_beside_valid_sites() -> None:
    sites = (
        _admit(ROUTER, _ref_intent(fixed_definition(), ROUTER), 1),
        _admit("router_2", _ref_intent(choice_definition(), "router_3"), 2),
    )
    with pytest.raises(RunnerRequestError):
        freeze_declarations(sites)


def test_an_inline_envelope_naming_another_router_still_scans_for_admit_to_refuse() -> None:
    definition = fixed_definition()
    intent = _inline_intent(definition, "router_2")

    declared = freeze_declarations((_admit(ROUTER, intent, 1),)).by_binding[ROUTER]

    assert declared.exact_intent == intent.encode("utf-8")
    assert declared.revision == definition_revision(definition)
    assert not declared.prepared


@pytest.mark.parametrize(
    "intent",
    [
        pytest.param("not json", id="not-json"),
        pytest.param(json.dumps({"schema": "screamingface.router-spec.v2"}), id="other-schema"),
        pytest.param(json.dumps(["screamingface.router-spec-ref.v1"]), id="array"),
    ],
)
def test_an_intent_that_does_not_claim_the_reference_scans_as_before(intent: str) -> None:
    scanned = freeze_declarations((_admit(ROUTER, intent, 1),))
    declared = scanned.by_binding[ROUTER]
    assert (declared.canonical_definition, declared.revision) == (None, None)
    assert not declared.prepared
    assert prepared_references(scanned) == {}


def test_a_valid_reference_scans_unprepared_and_carries_no_definition() -> None:
    intent = _ref_intent(fixed_definition(), ROUTER)
    declared = freeze_declarations((_admit(ROUTER, intent, 1),)).by_binding[ROUTER]
    assert (declared.canonical_definition, declared.revision) == (None, None)
    assert not declared.prepared


def test_prepared_references_lists_each_reference_by_binding_and_skips_inline() -> None:
    fixed, choice = fixed_definition(), choice_definition()
    scanned = freeze_declarations(
        (
            _admit("router_3", _ref_intent(fixed, "router_3"), 1),
            _admit(ROUTER, _ref_intent(choice, ROUTER), 2),
            _admit("router_2", _inline_intent(fixed, "router_2"), 3),
            _admit("router_4", _ref_intent(fixed, "router_4"), 4),
        )
    )

    found = prepared_references(scanned)

    assert list(found) == [ROUTER, "router_3", "router_4"]
    assert found == {
        ROUTER: reference(choice)["definition_ref"]["sha256"],
        "router_3": reference(fixed)["definition_ref"]["sha256"],
        "router_4": reference(fixed)["definition_ref"]["sha256"],
    }
    # WHY read-only: the resolver pins this mapping before its first await (C14).
    assert isinstance(found, MappingProxyType)


def test_prepared_references_of_an_unscanned_or_empty_set_is_empty() -> None:
    assert prepared_references(freeze_declarations(())) == {}
    assert prepared_references(freeze_declarations((), root_malformed=True)) == {}


# --- a claim strict JSON or the byte limit breaks is still a claim ----------------------------

_CLAIM = transport(reference(fixed_definition()))
_CLAIM_WITH_D = transport({**reference(fixed_definition()), "definition": fixed_definition()})
_TOKEN = f'"{REF_SCHEMA}"'


def _padded(text: str) -> str:
    """``text`` past the spec byte limit and still strict JSON: blanks after its first brace."""
    return "{" + " " * MAX_SPEC_BYTES + text[1:]


@pytest.mark.parametrize(
    "intent",
    [
        pytest.param(_CLAIM[:-1] + f',"router":"{ROUTER}"}}', id="duplicate-key"),
        pytest.param(_CLAIM[:-1] + f',"schema":{_TOKEN}}}', id="duplicate-schema"),
        pytest.param(_CLAIM[:-1] + ',"extra":NaN}', id="non-finite"),
        pytest.param(_padded(_CLAIM), id="oversize"),
        pytest.param(_padded(_CLAIM_WITH_D), id="oversize-with-definition"),
        # WHY: over the limit nothing is decoded, so an escaped schema is caught once decoded.
        pytest.param(
            _padded(_CLAIM_WITH_D).replace(_TOKEN, f'"{REF_SCHEMA[:-1]}\\u0031"'),
            id="oversize-escaped-schema",
        ),
    ],
)
def test_a_claim_strict_json_or_the_byte_limit_breaks_refuses_the_scan(intent: str) -> None:
    # INVARIANT: never inline, never a manifest revision, refused before any read.
    with pytest.raises(RunnerRequestError) as caught:
        freeze_declarations((_admit(ROUTER, intent, 1),))
    assert (caught.value.code, caught.value.permanent) == (DEFINITION_INVALID, True)


@pytest.mark.parametrize(
    "intent",
    [
        pytest.param(_CLAIM[:-1] + f',"router":"{ROUTER}"}}', id="duplicate-key"),
        pytest.param(_padded(_CLAIM), id="oversize"),
    ],
)
def test_admit_refuses_a_broken_claim_in_its_inline_codec_as_the_scan_does(intent: str) -> None:
    with pytest.raises(RouterSpecError) as scanned:
        definition_reference(intent)
    # WHY unchanged (`test_router_spec_ref`): ADMIT hands a text that is no readable reference to
    # the inline codec, which refuses it under the same byte limit and strict JSON.
    assert inline_router_spec(intent, None) == intent
    with pytest.raises(RouterSpecError) as admitted:
        parse_router_spec(inline_router_spec(intent, None))
    assert scanned.value.code == admitted.value.code == DEFINITION_INVALID


def _sized(text: str, size: int) -> str:
    """``text`` padded with blanks after its first brace to exactly ``size`` UTF-8 bytes."""
    return "{" + " " * (size - len(text.encode())) + text[1:]


def test_the_claim_limit_counts_utf8_bytes_not_characters() -> None:
    # INVARIANT: the limit is 65,536 UTF-8 bytes; a claim at it is still read.
    assert isinstance(definition_reference(_sized(_CLAIM, MAX_SPEC_BYTES)), RouterSpecRef)
    wide = _CLAIM[:-1] + ',"note":"' + "\u00e9" * (MAX_SPEC_BYTES // 2) + '"}'
    assert len(wide) <= MAX_SPEC_BYTES < len(wide.encode())
    for over in (_sized(_CLAIM, MAX_SPEC_BYTES + 1), wide):
        with pytest.raises(RouterSpecError, match="exceeds the byte limit"):
            definition_reference(over)
        with pytest.raises(RunnerRequestError) as caught:
            freeze_declarations((_admit(ROUTER, over, 1),))
        assert (caught.value.code, caught.value.permanent) == (DEFINITION_INVALID, True)


def test_an_inline_envelope_strict_json_or_the_limit_breaks_scans_as_before() -> None:
    definition = fixed_definition()
    inline = _inline_intent(definition, ROUTER)
    duplicate = inline[:-1] + f',"router":"{ROUTER}"}}'
    nested = json.dumps({"definition": {"schema": REF_SCHEMA}})[:-1] + ',"a":1,"a":2}'

    oversize = freeze_declarations((_admit(ROUTER, _padded(inline), 1),)).by_binding[ROUTER]
    broken = [
        freeze_declarations((_admit(ROUTER, text, 1),)).by_binding[ROUTER]
        for text in (duplicate, nested)
    ]

    # WHY unchanged: ADMIT's inline codec refuses both, with this same code, as before.
    assert oversize.revision == definition_revision(definition)
    assert [(d.canonical_definition, d.revision) for d in broken] == [(None, None)] * 2
    assert not any(d.prepared for d in (oversize, *broken))

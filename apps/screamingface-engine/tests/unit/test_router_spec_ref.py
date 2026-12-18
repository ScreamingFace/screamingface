"""The prepared Router reference codec: the rebuilt ``R`` and the closed digest (contract C2).

FEATURE: Router Recipe extension, Unit 6 prepared definition. ADMIT's documents decode ``R``, so
two codec properties are pinned here, where they are visible: ``R`` is the inline carrier's exact
text, not only its value, and ``definition_ref.sha256`` has one closed form, because a reader of
the prepared source is keyed by it.
INVARIANT: a text that does not claim the reference form is handed back unchanged, so the inline
codec alone refuses it, under the same 64 KiB bound and the same strict JSON.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from pydantic import ValidationError
from router_ref_support import REF_SCHEMA, definition_digest, reference, transport
from router_support import choice_definition, envelope, fixed_definition

from screamingface_engine.router_definition import canonical
from screamingface_engine.world.router_spec import RouterSpecError
from screamingface_engine.world.router_spec_ref import DefinitionRef, inline_router_spec

_HEX = hashlib.sha256(b"x").hexdigest()


def _with_prompt(prompt: str) -> dict[str, Any]:
    definition = fixed_definition()
    definition["candidates"][0]["model"]["prompt"] = prompt
    return definition


@pytest.mark.parametrize(
    "definition",
    [
        pytest.param(fixed_definition(), id="fixed-scoring"),
        pytest.param(choice_definition(), id="choice-scoring"),
        pytest.param(_with_prompt("Pay $5 or $HOME\x7f now"), id="dollar-and-del"),
        pytest.param(_with_prompt("Caf\u00e9 \u4e2d\u6587 questions"), id="raw-utf8"),
    ],
)
def test_the_rebuilt_envelope_is_the_inline_carriers_exact_text(
    definition: dict[str, Any],
) -> None:
    rebuilt = inline_router_spec(transport(reference(definition)), canonical(definition))

    # INVARIANT (C2): byte for byte, so the C16 bound measures what the inline carrier sends.
    assert rebuilt == transport(envelope(definition))


def _repeated_schema() -> str:
    return (
        '{"schema":' + json.dumps(REF_SCHEMA) + "," + transport(reference(fixed_definition()))[1:]
    )


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(transport(envelope(fixed_definition())), id="inline-envelope"),
        pytest.param("not json", id="not-json"),
        pytest.param(transport([reference(fixed_definition())]), id="json-array"),
        pytest.param(_repeated_schema(), id="repeated-key"),
        pytest.param(
            transport({**reference(fixed_definition()), "padding": "a" * 65_536}),
            id="reference-over-64-kib",
        ),
    ],
)
def test_a_text_that_does_not_claim_the_reference_form_is_returned_unchanged(text: str) -> None:
    assert inline_router_spec(text, canonical(fixed_definition())) == text


@pytest.mark.parametrize(
    "frozen",
    [
        pytest.param(b"\xff\xfe", id="not-utf8"),
        pytest.param(b'{"candidates":[}', id="not-json"),
        pytest.param(b'{"policy":1,"policy":2}', id="repeated-key"),
    ],
)
def test_frozen_bytes_that_match_the_digest_but_are_not_strict_json_are_refused(
    frozen: bytes,
) -> None:
    # INVARIANT (C14): corrupt frozen bytes refuse as the definition and never escape as a crash.
    document = reference(fixed_definition())
    document["definition_ref"]["sha256"] = "sha256:" + hashlib.sha256(frozen).hexdigest()

    with pytest.raises(RouterSpecError, match="not strict JSON"):
        inline_router_spec(transport(document), frozen)


def _definition_ref(sha256: object) -> dict[str, object]:
    return {"contract": "router-input-ref-v1", "kind": "definition", "sha256": sha256}


def test_a_definition_digest_of_64_lowercase_hex_is_read() -> None:
    digest = definition_digest(fixed_definition())

    assert DefinitionRef.model_validate(_definition_ref(digest)).sha256 == digest


@pytest.mark.parametrize(
    "sha256",
    [
        pytest.param("sha256:" + _HEX.upper(), id="uppercase-hex"),
        pytest.param("SHA256:" + _HEX, id="uppercase-prefix"),
        pytest.param("sha256:" + _HEX[:63], id="63-digits"),
        pytest.param("sha256:" + _HEX + "0", id="65-digits"),
        pytest.param("sha256:" + _HEX + "\n", id="trailing-newline"),
        pytest.param(_HEX, id="no-prefix"),
        pytest.param(1, id="not-a-string"),
    ],
)
def test_a_definition_digest_outside_its_closed_form_is_refused(sha256: object) -> None:
    with pytest.raises(ValidationError):
        DefinitionRef.model_validate(_definition_ref(sha256))

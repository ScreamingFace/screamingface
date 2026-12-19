"""The shared private original-carrier encoder: an ADMIT's literal intent bytes (C2, C3, C9, C16).

FEATURE: Unit 6. One encoder writes both C2 forms of an ADMIT's literal intent: the
inline compiler's ``router-spec.v1`` envelope ``R`` and the stored reader's ``router-spec-ref.v1``
reference to ``R``'s ``D``.
STORY: as the Router compiler and as the stored-Recipe reader, I write and prove one byte form.
INVARIANT: C3's transport form (sorted compact JSON, ``$`` and DEL escaped, other text raw, C9)
within 64 KiB of UTF-8 bytes (C16); the reference's sha256 is ``D``'s raw C3 digest, never the
revision.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy

import pytest
import test_router_accounting_prepared_reference_refusals as refusals
from _router_fixtures import CASES
from _router_mutations import envelope
from test_router_subset_vote_metadata import PINS
from url4 import Text

from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.router_carrier import (
    carrier_text,
    reference_carrier,
    reference_envelope,
)
from screamingface._evaluation.router_definitions import definition_digest

_MAX = 65_536
_OVER = "sf.Router definition is larger than 64 KiB: shorten its text fields"
_SURROGATE = (
    "sf.Router definition must be valid UTF-8 text: a prompt, a parameter or a pattern "
    "holds a lone surrogate"
)
offline = refusals.offline
no_io = refusals.no_io


def _intent(url4: str) -> str:
    """The one ADMIT's literal intent text in a compiled Candidate."""

    intent = refusals._admit(url4).intent
    assert isinstance(intent, Text)
    return intent.value


def test_the_compiler_writes_the_shared_inline_carrier(no_io: None) -> None:
    url4 = compile_candidate(refusals._router("co\u00fbte $5"), operators=PINS).url4
    written = _intent(url4)
    value = json.loads(written)

    assert written == carrier_text(value) == refusals._carrier(value)
    # WHY these two: C9 escapes `$` in the carrier and keeps other text raw. Authoring refuses
    # DEL in a prompt or a parameter, so the bound test below writes it at the carrier.
    assert "\\u0024" in written and "\u00fb" in written


def _padded(pad: str, over: int) -> dict[str, str]:
    """``{"k": text}`` whose carrier is exactly 64 KiB (``over`` more ASCII bytes past it)."""

    frame = len(carrier_text({"k": ""}).encode())
    cost = len(carrier_text({"k": pad}).encode()) - frame
    count = (_MAX - frame) // cost
    return {"k": pad * count + "x" * (_MAX - frame - count * cost + over)}


@pytest.mark.parametrize("over", [0, 1])
@pytest.mark.parametrize("pad", ["x", "\u00e9", "$", "\x7f"])
def test_the_carrier_is_bounded_by_its_exact_escaped_utf8_bytes(pad: str, over: int) -> None:
    """``é`` counts two bytes, ``$`` and DEL six: the bound is on the bytes the carrier writes."""

    value = _padded(pad, over)
    assert len(refusals._carrier(value).encode()) == _MAX + over
    # WHY: code points or raw JSON bytes stay under the bound, so they would never refuse.
    assert len(value["k"]) < _MAX or pad == "x"

    if over:
        with pytest.raises(ValueError, match=f"^{re.escape(_OVER)}$"):
            carrier_text(value)
    else:
        assert carrier_text(value) == refusals._carrier(value)


def test_a_lone_surrogate_is_refused_with_the_compile_message() -> None:
    with pytest.raises(ValueError, match=f"^{re.escape(_SURROGATE)}$"):
        carrier_text({"k": "a\ud800b"})


@pytest.mark.parametrize("over", [0, 1])
def test_the_compiler_bounds_the_exact_inline_r(over: int, no_io: None) -> None:
    probe = refusals._case(refusals._router("x")).envelope
    size = 1 + _MAX - len(refusals._carrier(probe).encode()) + over
    router = refusals._router("x" * size)

    if over:
        with pytest.raises(ValueError, match=f"^{re.escape(_OVER)}$"):
            compile_candidate(router, operators=PINS)
    else:
        written = _intent(compile_candidate(router, operators=PINS).url4)
        assert len(written.encode()) == _MAX


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_reference_carrier_is_the_contract_form_with_the_raw_digest(case: str) -> None:
    value = envelope(compile_candidate(CASES[case]()).url4)
    before = deepcopy(value)

    reference = reference_envelope(value)

    assert reference == refusals._reference(value)
    assert set(reference) == {
        "schema",
        "router",
        "revision",
        "revision_scheme",
        "calls",
        "definition_ref",
    }
    assert set(reference["definition_ref"]) == {"contract", "kind", "sha256"}
    digest = reference["definition_ref"]["sha256"]
    assert digest == definition_digest(value["definition"]) != value["revision"]
    assert reference_carrier(value) == carrier_text(reference) == refusals._carrier(reference)
    assert value == before

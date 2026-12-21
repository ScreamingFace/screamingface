"""The SIMILARITY_SPEC parser (OME-2183 unit 3, similarity-route).

FEATURE: OME-2183 similarity vote, unit 3: the route reads one SIMILARITY_SPEC text, and a text that
breaks the spec contract fails with combine_spec_invalid.
STORY: as the Engine, I refuse a similarity spec that names an unknown key, a bad model or a member
name that is not member_N, and I never echo the value in the message.
INVARIANT defended: the same code as a combine spec (combine_spec_invalid), no value in a message.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from combine_similarity_support import SIMILARITY_MODEL, similarity_intent, step

from screamingface_engine.combine.ports import CombineError
from screamingface_engine.combine.similarity_spec import (
    SIMILARITY_SPEC_SCHEMA,
    parse_similarity_spec,
)


def _without(key: str) -> str:
    spec: dict[str, Any] = {
        "schema": SIMILARITY_SPEC_SCHEMA,
        "model": SIMILARITY_MODEL,
        "members": ["member_1"],
        "extract": step("whole@1"),
        "normalize": step("identity@1"),
    }
    del spec[key]
    return json.dumps(spec)


def test_a_valid_spec_parses():
    spec = parse_similarity_spec(similarity_intent())

    assert spec.model == SIMILARITY_MODEL
    assert spec.members == ("member_1", "member_2", "member_3")
    assert spec.extract.op == "whole@1"
    assert spec.normalize is not None
    assert spec.normalize.op == "identity@1"


def test_a_null_normalize_is_accepted():
    spec = parse_similarity_spec(similarity_intent(normalize=None))

    assert spec.normalize is None


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        _without("members"),
        similarity_intent(reduce=step("similarity_mode@1")),
        similarity_intent(schema="screamingface.combine-spec.v1"),
        similarity_intent(model=""),
        similarity_intent(model=123),
        similarity_intent(model="m" * 257),
        similarity_intent(model="a\nb"),
        similarity_intent(model=" padded"),
        similarity_intent(members=[]),
        similarity_intent(members=["member_1", "member_1"]),
        similarity_intent(members=["secret_member"]),
        similarity_intent(extract=None),
        similarity_intent(extract={"op": "whole@1"}),
        similarity_intent(extract=step("not an id")),
        similarity_intent(normalize={"op": 1, "args": {}}),
        '{"schema": 1, "schema": 2}',
    ],
)
def test_an_invalid_spec_is_combine_spec_invalid(text: str):
    with pytest.raises(CombineError) as caught:
        parse_similarity_spec(text)

    assert caught.value.code == "combine_spec_invalid"


def test_a_member_name_is_not_echoed_in_the_failure():
    with pytest.raises(CombineError) as caught:
        parse_similarity_spec(similarity_intent(members=["secret_member"]))

    assert "secret_member" not in str(caught.value)

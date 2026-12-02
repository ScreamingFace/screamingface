"""The connector's param projection turns ``response_format_b64`` back into ``response_format``.

FEATURE (OME-1875): url4's ``param-value`` admits only ALPHA / DIGIT / ``.-_,:/``, so a judge's
structured-output request crosses the wire as base64url JSON without padding. ``model_params``
(what the connector spreads into the gateway chat body) decodes it into the standard
``response_format`` object the gateway accepts (OME-584).

INVARIANTS: a call without the param projects exactly as before; a value that is not base64url
JSON for an object is refused by name before any gateway call, never sent as a string.
"""

from __future__ import annotations

import base64
import json

import pytest

from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.request_parameters import model_params


def _encoded(value: object) -> str:
    """``value`` as the judge writes it: compact JSON, base64url, no ``=`` padding."""

    text: str = json.dumps(value, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def test_the_param_becomes_the_response_format_object_in_its_place() -> None:
    response_format: dict[str, object] = {
        "type": "json_schema",
        "json_schema": {
            "name": "individual_criteria_score",
            "schema": {"type": "object", "required": ["score"]},
            "description": None,
            "strict": None,
        },
    }

    body: dict[str, object] = model_params(
        {"temperature": "0", "response_format_b64": _encoded(response_format), "seed": "2"}
    )

    assert body == {"temperature": 0, "response_format": response_format, "seed": 2}
    assert list(body) == ["temperature", "response_format", "seed"]


def test_the_docstring_example_decodes_without_padding() -> None:
    # 22 bytes of JSON → 30 base64 characters plus "==", which the wire drops.
    assert model_params({"response_format_b64": "eyJ0eXBlIjoianNvbl9vYmplY3QifQ"}) == {
        "response_format": {"type": "json_object"}
    }


def test_a_call_without_the_param_projects_as_before() -> None:
    assert model_params({"temperature": "0", "max_tokens": "131072", "web_search": "false"}) == {
        "temperature": 0,
        "max_tokens": 131072,
    }


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("not*base64", "base64url-encoded JSON"),
        (_encoded(["json_object"]), "a JSON object"),
        (base64.urlsafe_b64encode(b"not json").decode().rstrip("="), "base64url-encoded JSON"),
        # WHY: "." is a legal url4 param character but not base64; a lenient decoder skips the
        # dots and reads {"type":"json_object"}, a format nobody sent.
        ("eyJ0eXBlIjoi....anNvbl9vYmplY3QifQ", "base64url-encoded JSON"),
    ],
    ids=["not base64", "a JSON array", "not JSON", "stray dots"],
)
def test_a_malformed_value_is_refused_by_name(value: str, words: str) -> None:
    with pytest.raises(RunnerRequestError, match=words) as raised:
        model_params({"response_format_b64": value})
    assert raised.value.code == "model_parameter_invalid"


def test_both_spellings_at_once_are_refused() -> None:
    # WHY: they are one setting; letting one silently win would send a format nobody chose.
    with pytest.raises(RunnerRequestError, match="both response_format_b64 and response_format"):
        model_params(
            {"response_format_b64": _encoded({"type": "json_object"}), "response_format": "x"}
        )

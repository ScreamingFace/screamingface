"""The URL4-Auth-Token parser: the header's shape, its checks and its refusal text.

Plan ids SR-1 to SR-3 (spec D6.2, D6.4): a valid header gives its host and token, a malformed
header is refused, and no refusal text holds a part of the header value.
"""

from __future__ import annotations

import base64
import json

import pytest

from screamingface_engine.source_credentials import SourceCredentialError, parse_source_credentials

TOKEN = "syfthub-pat-SECRET-7f3a"


def _payload(**overrides: object) -> dict[str, object]:
    return {
        "target_identity": "hub.test",
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": TOKEN,
        **overrides,
    }


def _encode(payload: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def _header(host: str = "hub.test", payload: object | None = None) -> str:
    return f"{host}:{_encode(_payload() if payload is None else payload)}"


_BAD = [
    pytest.param([_header(), _header()], id="two-values"),
    pytest.param([_header() + "," + _header()], id="comma"),
    pytest.param([_encode(_payload())], id="no-colon"),
    pytest.param([":" + _encode(_payload())], id="empty-host"),
    pytest.param(["hub.test:"], id="empty-payload"),
    pytest.param(["hub.test:@@@!!"], id="bad-base64"),
    pytest.param(
        ["hub.test:" + base64.urlsafe_b64encode(b"not json " + TOKEN.encode()).decode()],
        id="not-json",
    ),
    pytest.param([_header(payload=[TOKEN])], id="json-array"),
    pytest.param([_header("other.test")], id="other-host"),
    pytest.param([_header(payload=_payload(target_type="abc_node"))], id="target-type"),
    pytest.param([_header(payload=_payload(credential_type="Basic"))], id="credential-type"),
    pytest.param([_header(payload=_payload(credential_value="  "))], id="empty-value"),
    pytest.param([_header(payload=_payload(credential_value=123))], id="non-text-value"),
    pytest.param([_header(payload=_payload(pad="y" * 9000))], id="too-large"),
]


def test_a_valid_header_gives_the_host_and_its_token() -> None:
    """SR-1: a valid header gives {host: token}."""
    assert parse_source_credentials([_header()]) == {"hub.test": TOKEN}


@pytest.mark.parametrize("suffix", ["", "a", "ab"])
def test_base64_padding_is_optional(suffix: str) -> None:
    """SR-1: a header with or without base64 padding gives the same token."""
    token = TOKEN + suffix
    padded = _header(payload=_payload(credential_value=token))
    unpadded = padded.rstrip("=")
    assert parse_source_credentials([padded]) == {"hub.test": token}
    assert parse_source_credentials([unpadded]) == {"hub.test": token}


def test_one_of_the_padding_cases_has_base64_padding() -> None:
    """SR-1: the three token lengths of the padding test give three JSON lengths,
    so one header has `=` padding."""
    headers = [_header(payload=_payload(credential_value=TOKEN + s)) for s in ("", "a", "ab")]
    assert any("=" in header for header in headers)


def test_no_header_gives_no_credential() -> None:
    """SR-1: no header value gives no credential."""
    assert parse_source_credentials([]) == {}


def test_the_host_is_matched_without_letter_case_and_keeps_its_port() -> None:
    """SR-1: the host key is lower case, and a port stays part of the key."""
    assert parse_source_credentials(["HUB.Test:" + _encode(_payload())]) == {"hub.test": TOKEN}
    with_port = _header("hub.test:8443", _payload(target_identity="hub.test:8443"))
    assert parse_source_credentials([with_port]) == {"hub.test:8443": TOKEN}


def test_other_payload_keys_are_ignored() -> None:
    """SR-1: payload keys other than the four checked ones are ignored."""
    assert parse_source_credentials([_header(payload=_payload(rid="r-1", timestamp=1))]) == {
        "hub.test": TOKEN
    }


def test_white_space_around_the_value_is_removed() -> None:
    """SR-1: white space at the two ends of the header value is removed."""
    assert parse_source_credentials(["  " + _header() + " "]) == {"hub.test": TOKEN}


@pytest.mark.parametrize("values", _BAD)
def test_a_malformed_header_is_refused(values: list[str]) -> None:
    """SR-2: each malformed header is refused with SourceCredentialError."""
    with pytest.raises(SourceCredentialError):
        parse_source_credentials(values)


@pytest.mark.parametrize("values", _BAD)
def test_the_refusal_text_holds_no_part_of_the_value(values: list[str]) -> None:
    """SR-3: no refusal text holds the token or a part of the value; no cause is chained."""
    with pytest.raises(SourceCredentialError) as info:
        parse_source_credentials(values)
    err = info.value
    text = str(err)
    assert TOKEN not in text
    for value in values:
        for part in value.split(":"):
            if len(part) >= 8:
                assert part not in text
    assert err.__suppress_context__ or err.__cause__ is None


def test_the_error_is_a_value_error() -> None:
    """SR-2: the refusal is a ValueError, as the other named header refusals are."""
    assert issubclass(SourceCredentialError, ValueError)

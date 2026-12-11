"""The credential lane, part 1: the env key, the JSON form and the one header reader.

SyftHub route, plan U2, SC-1, SC-2, SC-8.
"""

from __future__ import annotations

import base64
import json

import pytest
from starlette.datastructures import Headers

from screamingface_engine import job_env
from screamingface_engine.source_credentials import (
    SourceCredentialError,
    source_credentials_from_env,
    source_credentials_from_headers,
    source_credentials_from_json,
    source_credentials_to_env,
    source_credentials_to_json,
)
from screamingface_engine.worker.warm_pool import deploy_env

TOKEN = "syfthub-pat-SECRET-7f3a"
CREDS = {"hub.test": TOKEN}
COMPACT = '{"hub.test":"syfthub-pat-SECRET-7f3a"}'


def _header(host: str = "hub.test", token: str = TOKEN) -> str:
    payload = {
        "target_identity": host,
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": token,
    }
    return f"{host}:{base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()}"


def test_the_json_form_is_compact_with_sorted_keys() -> None:
    """SC-1: the JSON form is compact and its keys are sorted, so one mapping has one spelling."""
    assert source_credentials_to_json({"z.test": "b", "hub.test": TOKEN}) == (
        '{"hub.test":"syfthub-pat-SECRET-7f3a","z.test":"b"}'
    )


def test_no_credential_has_no_json_and_no_env_key() -> None:
    """SC-1: a request with no credential writes no JSON and no env key."""
    assert source_credentials_to_json(None) is None
    assert source_credentials_to_json({}) is None
    assert source_credentials_to_env(None) == {}
    assert source_credentials_to_env({}) == {}


def test_a_mapping_goes_to_the_env_key_and_back() -> None:
    """SC-1: a mapping round-trips through the env key and through its JSON form."""
    env = source_credentials_to_env(CREDS)

    assert env == {"URL4_CLOUD_SOURCE_CREDENTIALS": COMPACT}
    assert source_credentials_from_env(env) == CREDS
    assert source_credentials_from_json(COMPACT) == CREDS


def test_an_absent_or_blank_value_reads_as_no_credential() -> None:
    """SC-1: an absent or blank stored value reads as no credential, not as an error."""
    assert source_credentials_from_json(None) == {}
    assert source_credentials_from_json("  ") == {}
    assert source_credentials_from_env({}) == {}


@pytest.mark.parametrize(
    "value",
    [
        "not json " + TOKEN,
        f'["{TOKEN}"]',
        f'{{"hub.test": ["{TOKEN}"]}}',
        '{"hub.test": "  "}',
        f'{{"": "{TOKEN}"}}',
    ],
)
def test_a_malformed_stored_value_is_refused_without_its_text(value: str) -> None:
    """SC-1: a malformed stored value is refused, and the refusal never holds the token."""
    with pytest.raises(ValueError) as from_json:
        source_credentials_from_json(value)
    assert TOKEN not in str(from_json.value)

    with pytest.raises(ValueError) as from_env:
        source_credentials_from_env({job_env.SOURCE_CREDENTIALS: value})
    assert "URL4_CLOUD_SOURCE_CREDENTIALS" in str(from_env.value)
    assert TOKEN not in str(from_env.value)


def test_the_key_is_written_by_the_app_and_is_no_secret() -> None:
    """SC-2: the credential key is written by the App per run and is not a Secret."""
    assert job_env.SOURCE_CREDENTIALS == "URL4_CLOUD_SOURCE_CREDENTIALS"
    assert job_env.SOURCE_CREDENTIALS in job_env.WRITTEN_BY_APP
    assert job_env.SOURCE_CREDENTIALS not in job_env.DEPLOY_TIME
    assert job_env.SECRET == frozenset()


def test_the_syfthub_settings_are_deploy_time_names() -> None:
    """SC-2 (carry-over b): the two SyftHub settings are deploy-time names."""
    assert job_env.SYFTHUB_URL == "URL4_CLOUD_SYFTHUB_URL"
    assert job_env.SYFTHUB_SPACE_URL == "URL4_CLOUD_SYFTHUB_SPACE_URL"
    for name in (job_env.SYFTHUB_URL, job_env.SYFTHUB_SPACE_URL):
        assert name in job_env.DEPLOY_TIME
        assert name not in job_env.WRITTEN_BY_APP


def test_a_warm_child_never_keeps_a_credential_from_the_worker_env() -> None:
    """SC-8: a warm child's base environment drops the caller's credential and keeps the rest."""
    environ = {
        job_env.SOURCE_CREDENTIALS: COMPACT,
        "PATH": "/bin",
        job_env.SYFTHUB_SPACE_URL: "https://space.test",
    }

    assert deploy_env(environ) == {"PATH": "/bin", job_env.SYFTHUB_SPACE_URL: "https://space.test"}


def test_the_header_reader_reads_one_value_from_request_headers() -> None:
    """SC-1 (carry-over c): the one header reader reads a Starlette request and a plain mapping."""
    raw = Headers(raw=[(b"url4-auth-token", _header().encode())])

    assert source_credentials_from_headers(raw) == CREDS
    assert source_credentials_from_headers({"URL4-Auth-Token": _header()}) == CREDS
    assert source_credentials_from_headers(Headers(raw=[])) == {}
    assert source_credentials_from_headers({}) == {}


def test_the_header_reader_refuses_a_repeated_header() -> None:
    """SC-1 (carry-over c): a header sent twice is refused, never one of its values picked."""
    h = _header().encode()
    raw = Headers(raw=[(b"url4-auth-token", h), (b"url4-auth-token", h)])

    with pytest.raises(SourceCredentialError):
        source_credentials_from_headers(raw)


def test_the_header_reader_refuses_a_malformed_header() -> None:
    """SC-1 (carry-over c): a header whose payload does not decode is refused."""
    with pytest.raises(SourceCredentialError):
        source_credentials_from_headers({"URL4-Auth-Token": "hub.test:@@@!!"})


def test_the_header_reader_matches_a_plain_mapping_without_letter_case() -> None:
    """SC-1 (carry-over c): a plain mapping with the lower-case wire name gives the credential."""
    assert source_credentials_from_headers({"url4-auth-token": _header()}) == CREDS


def test_the_header_reader_refuses_two_spellings_in_a_plain_mapping() -> None:
    """SC-1 (carry-over c): two spellings of the name in one mapping are a repeated header."""
    h = _header()
    with pytest.raises(SourceCredentialError):
        source_credentials_from_headers({"URL4-Auth-Token": h, "url4-auth-token": h})

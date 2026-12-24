"""What a worker reads from its own prepared input grant (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as a worker that began a prepared root GET, I name
the claim and epoch of the grant its child read with in the run's end report, without the App's
key.

INVARIANT: a worker reads a grant without its MAC, so nothing it reads is trusted: the App checks
the pair a report names against its own granted rows.
INVARIANT: one token format, read the same way by the App's key and by a worker.
"""

from __future__ import annotations

import base64
from typing import Any

import pytest
from test_prepared_claim_grant import OTHER, SECRET, _forged, _grant, _parts

from screamingface_engine.prepared_grant_token import MAX_GRANT_CHARS, read_grant
from screamingface_engine.runs.prepared_grant import GrantKey

KEY = GrantKey(SECRET.encode())


def _with(index: int, value: object) -> str:
    parts = _parts(KEY)
    parts[index] = value
    return _forged(parts)


def test_a_worker_reads_the_grant_a_token_names_without_the_key() -> None:
    grant = _grant(KEY)

    assert read_grant(KEY.sign(grant)) == grant


def test_a_token_under_another_key_reads_alike_and_never_verifies() -> None:
    token = _forged(_parts(KEY), OTHER)

    assert (read_grant(token), KEY.verify(token)) == (_grant(KEY), None)


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("", id="empty"),
        pytest.param(123, id="not-text"),
        pytest.param(_forged(_parts(KEY), version="v2"), id="another-version"),
        pytest.param(KEY.sign(_grant(KEY)) + ".x", id="four-pieces"),
        pytest.param("v1." + "a" * MAX_GRANT_CHARS + "." + "0" * 64, id="too-long"),
        pytest.param("v1.a!b." + "0" * 64, id="body-alphabet"),
        pytest.param("v1.YQ." + "0" * 63, id="short-mac"),
        pytest.param(
            "v1." + base64.urlsafe_b64encode(b"{}").rstrip(b"=").decode() + "." + "0" * 64,
            id="not-a-list",
        ),
        pytest.param(_forged(_parts(KEY)[:-1]), id="a-part-short"),
        pytest.param(_with(4, 0), id="epoch-zero"),
        pytest.param(_with(4, True), id="epoch-bool"),
        pytest.param(_with(2, "00000000-0000-4000-8000-00000000000A"), id="claim-not-canonical"),
        pytest.param(_with(7, "2026-12-20T12:00:00"), id="cutoff-naive"),
    ],
)
def test_anything_that_is_not_a_grant_reads_as_none(token: Any) -> None:
    assert read_grant(token) is None

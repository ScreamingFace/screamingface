"""A verified capability's signed ``exp`` as an instant (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A prepared GET is admitted only before its token's
``exp``, and a stop's marker is kept by the stop token's ``exp``: both read it here.
INVARIANT: only an integer ``exp`` is an instant; any other, or none, is None, never a guess.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from screamingface_engine.auth import JwtCodec
from screamingface_engine.rest.runs_boundary import signed_expiry

T0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def test_a_minted_capabilitys_expiry_is_its_lifetime_past_its_issue() -> None:
    codec = JwtCodec(secret="s" * 32, iat_window_s=60, capability_lifetime_s=58_800)
    claims = codec.verify(codec.sign("topic", T0), T0)

    expiry = signed_expiry(claims)

    assert expiry == datetime.fromtimestamp(int(T0.timestamp()) + 58_800, UTC)


@pytest.mark.parametrize(
    "claims",
    [{}, {"exp": None}, {"exp": True}, {"exp": "1766300000"}, {"exp": 1.5e9}, {"exp": 10**20}],
    ids=["missing", "null", "bool", "text", "float", "out of range"],
)
def test_no_usable_expiry_is_none(claims: dict[str, object]) -> None:
    assert signed_expiry(claims) is None

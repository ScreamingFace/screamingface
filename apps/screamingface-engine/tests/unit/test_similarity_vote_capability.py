"""Similarity vote capability ID (OME-2183, contracts C11).

FEATURE: `similarity-vote-v1` is a recognized capability ID. It has no dependency, so it may be
advertised alone or with `router-v1`. The default advertised set stays dormant (`[]`).
INVARIANT defended: an unknown capability ID is still refused; the new ID is recognized on both the
env seam and the code seam, and the default never advertises it.
"""

import pytest
from pydantic import ValidationError

from screamingface_engine.config import (
    RECOGNIZED_CAPABILITY_IDS,
    SIMILARITY_VOTE_CAPABILITY_ID,
    Settings,
)

_VAR = "URL4_CLOUD_ADVERTISED_CAPABILITIES"


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.delenv(_VAR, raising=False)
    return monkeypatch


def test_the_id_is_similarity_vote_v1_and_recognized() -> None:
    assert SIMILARITY_VOTE_CAPABILITY_ID == "similarity-vote-v1"
    assert SIMILARITY_VOTE_CAPABILITY_ID in RECOGNIZED_CAPABILITY_IDS


def test_code_seam_admits_the_id_alone(isolated_env: pytest.MonkeyPatch) -> None:
    settings = Settings(advertised_capabilities=["similarity-vote-v1"])
    assert settings.advertised_capabilities == ["similarity-vote-v1"]


def test_code_seam_admits_the_id_with_router(isolated_env: pytest.MonkeyPatch) -> None:
    settings = Settings(advertised_capabilities=["router-v1", "similarity-vote-v1"])
    assert sorted(settings.advertised_capabilities) == ["router-v1", "similarity-vote-v1"]


def test_env_seam_admits_the_id(isolated_env: pytest.MonkeyPatch) -> None:
    isolated_env.setenv(_VAR, '["similarity-vote-v1"]')
    assert Settings().advertised_capabilities == ["similarity-vote-v1"]


def test_unknown_id_is_still_refused(isolated_env: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        Settings(advertised_capabilities=["similarity-vote-v2"])


def test_default_settings_still_advertises_nothing(isolated_env: pytest.MonkeyPatch) -> None:
    assert Settings().advertised_capabilities == []

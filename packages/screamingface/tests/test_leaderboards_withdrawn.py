"""A submission the owner withdrew is refused with a named, permanent code (OME-1728).

STORY: as a submitter retrying a run I withdrew, the error tells me it was withdrawn, not that the
board and my client disagree on the contract.
"""

from __future__ import annotations

import httpx
import pytest
from test_leaderboards import _candidate_result, _sync_client

import screamingface as sf


def test_submit_names_a_withdrawn_submission_as_permanent() -> None:
    client = _sync_client(
        lambda _: httpx.Response(410, json={"detail": "this submission was withdrawn"})
    )

    with client, pytest.raises(sf.LeaderboardError) as exc_info:
        client.leaderboards.submit(_candidate_result())

    error = exc_info.value
    assert (error.code, error.status, error.retryable) == ("score_withdrawn", 410, False)

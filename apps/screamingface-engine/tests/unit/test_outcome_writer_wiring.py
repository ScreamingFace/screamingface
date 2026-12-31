"""The App's `/metrics` tell whether its outcome writer works (OME-1785, E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as an operator, I see that outcomes are not being written before
the broker drops the first of them.
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.app import create_app
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.config import Settings
from screamingface_engine.runs.wiring import install_runs

_PREFIX = "screamingface_engine_outcome_writer"


def test_an_app_with_runs_on_reports_its_writer(tmp_path: Path) -> None:
    app = create_app()
    stream = InMemoryCandidateOutcomeStream()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    install_runs(app, settings, stream, local=True, writer_retry_s=60)

    with TestClient(app) as client:
        assert f"{_PREFIX}_stalled 0.0" in client.get("/metrics").text
        assert client.portal is not None
        client.portal.call(stream.publish, "a topic no Run has", CandidateOutcome("succeeded"))
        deadline = time.monotonic() + 5
        while stream.flow.held or stream.flow.unbound_since is not None:
            assert time.monotonic() < deadline, "the writer never pulled"
            time.sleep(0.01)
        body = client.get("/metrics").text

    assert f"{_PREFIX}_local_held 0.0" in body
    assert f"{_PREFIX}_rebinds_total 0.0" in body


def test_an_app_with_runs_off_reports_no_writer() -> None:
    with TestClient(create_app()) as client:
        assert _PREFIX not in client.get("/metrics").text

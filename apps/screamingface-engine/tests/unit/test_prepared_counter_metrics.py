"""The prepared root GET counters on the App's /metrics (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, operator signals. The collector reads the stops' and the
outcome consumer's counts at scrape time, like every other getter-based collector here.
INVARIANT: no labels: a topic or an admission id never reaches a metric. Both series are absent
while prepared stops are off, never a confident zero.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.metrics import Metrics, build_metrics, register_prepared_metrics
from screamingface_engine.testing import InMemoryEventStream

SECRET = "prepared-counter-metrics-secret-0123456789"
UNBOUND = "screamingface_engine_prepared_proposal_unbound_total"
MISMATCH = "screamingface_engine_prepared_terminal_mismatch_total"


def _samples(metrics: Metrics) -> dict[str, tuple[dict[str, str], float]]:
    return {
        sample.name: (sample.labels, sample.value)
        for metric in metrics.registry.collect()
        for sample in metric.samples
        if sample.name.startswith("screamingface_engine_prepared_")
    }


def test_the_collector_renders_both_counters_without_labels() -> None:
    metrics = build_metrics()
    register_prepared_metrics(
        metrics,
        lambda: SimpleNamespace(terminal_mismatches=2),
        lambda: SimpleNamespace(unbound_proposals=3),
    )

    assert _samples(metrics) == {UNBOUND: ({}, 3.0), MISMATCH: ({}, 2.0)}


def test_the_collector_is_absent_while_prepared_stops_are_off() -> None:
    metrics = build_metrics()
    register_prepared_metrics(metrics, lambda: None, lambda: None)

    assert _samples(metrics) == {}


def test_the_apps_scrape_exports_the_counters_it_holds() -> None:
    app = create_app(Settings(jwt_secret=SECRET), stream=InMemoryEventStream(), job_runner=None)

    with TestClient(app) as client:
        assert "screamingface_engine_prepared_" not in client.get("/metrics").text
        app.state.prepared_stops = SimpleNamespace(terminal_mismatches=4)
        app.state.prepared_outcomes = SimpleNamespace(unbound_proposals=5)
        text = client.get("/metrics").text

    assert f"{MISMATCH} 4.0" in text.splitlines()
    assert f"{UNBOUND} 5.0" in text.splitlines()

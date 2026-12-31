"""The outcome writer's series on the App's `/metrics` (OME-1785, E5 P1 spec R4)."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
from prometheus_client.metrics_core import Metric

from screamingface_engine.metrics import Metrics
from screamingface_engine.runs.frame_fallback import FrameFallbacks
from screamingface_engine.runs.writer_alarm import WriterAlarm

_PREFIX = "screamingface_engine_outcome_writer"
_FALLBACK = "screamingface_engine_r7_fallback_without_record"


class _OutcomeWriterCollector:
    """INVARIANT: no labels: a topic never reaches a metric. No series while Runs are off."""

    def __init__(
        self,
        get_alarm: Callable[[], WriterAlarm | None],
        get_fallbacks: Callable[[], FrameFallbacks | None],
    ) -> None:
        self._get_alarm = get_alarm
        self._get_fallbacks = get_fallbacks

    def collect(self) -> Iterable[Metric]:
        if (fallbacks := self._get_fallbacks()) is not None:
            yield from _fallback_series(fallbacks)
        alarm = self._get_alarm()
        if alarm is None:
            return
        flow = alarm.flow
        gauges = [
            ("stalled", "1 while Candidate outcomes are not being written.", alarm.stalled),
            ("park_saturated", "1 while the writer holds all it may hold.", flow.pulls_paused),
            ("pulls_paused", "1 while the writer does not pull.", flow.pulls_paused),
            ("local_held", "Outcomes the writer fetched and has not acked.", flow.held),
            ("last_commit_age_s", "Seconds since the last outcome.", alarm.last_commit_age_s),
        ]
        if (backlog := flow.backlog) is not None:
            gauges += [
                ("num_pending", "Outcomes the broker never delivered yet.", backlog.pending),
                ("num_ack_pending", "Outcomes delivered and not acked.", backlog.ack_pending),
                ("num_redelivered", "Unacked outcomes delivered again.", backlog.redelivered),
            ]
        for name, text, value in gauges:
            yield GaugeMetricFamily(f"{_PREFIX}_{name}", text, value=float(value))
        yield CounterMetricFamily(
            f"{_PREFIX}_rebinds_total",
            "Times a dead pull of the outcome stream was bound again.",
            value=float(flow.rebinds),
        )
        yield CounterMetricFamily(
            f"{_PREFIX}_probe_errors_total",
            "Probes of the writer's consumer that failed.",
            value=float(flow.probe_errors),
        )
        yield CounterMetricFamily(
            f"{_PREFIX}_nats_acl_errors_total",
            "Permission errors the broker reported on the App's outcome connection. A rising count "
            "means the App's NATS user may not pull outcomes, or publish them.",
            value=float(flow.acl_errors),
        )


def _fallback_series(fallbacks: FrameFallbacks) -> Iterable[Metric]:
    yield CounterMetricFamily(
        f"{_FALLBACK}_attempt_total",
        "Candidates settled from their terminal frame because no outcome came in time.",
        value=float(fallbacks.attempts),
    )
    yield CounterMetricFamily(
        f"{_FALLBACK}_won_total",
        "Of those, the ones that ended their Candidate, with no cost and no record.",
        value=float(fallbacks.won),
    )


def register_outcome_writer_metrics(
    metrics: Metrics,
    get_alarm: Callable[[], WriterAlarm | None],
    get_fallbacks: Callable[[], FrameFallbacks | None] = lambda: None,
) -> None:
    metrics.registry.register(_OutcomeWriterCollector(get_alarm, get_fallbacks))


__all__ = ["register_outcome_writer_metrics"]

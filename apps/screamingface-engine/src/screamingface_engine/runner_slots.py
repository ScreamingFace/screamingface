"""The runner slot reports: what a runner says about its slots, and what the App keeps of it
(OME-2133 spec D1, D3).

FEATURE: runner-pool autoscaling. Each runner process publishes its busy slot count on a core
NATS subject (`worker/slot_report.py`). The App records the reports in a `SlotReportTable`
(`adapters/runner_slots_nats.py`), and the runner-demand sampler reads the table's counts as the
running runs on live runners.

WHY the runners and not the broker: the broker's `num_ack_pending` leaves out runs that still
execute (OME-2133: 14 read while 27 executed), so the autoscaler kept too few pods.

LAYERING: a shared leaf. The worker imports the codec and the App imports the table. It imports
`subjects` and the standard library only, and does no I/O.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass

from screamingface_engine.subjects import SLOT_REPORT_SUBJECT_PREFIX

# A runner repeats its report this often with no change, so the App's copy does not expire.
REPORT_INTERVAL_S = 15.0
# The App drops a report this long after its last refresh. WHY 3 intervals: core NATS can lose a
# message, and two lost reports in a row must not drop a runner from the count.
REPORT_EXPIRY_S = 45.0
# After the subscription starts, the table gives no counts for this long. WHY longer than two
# intervals: until every runner has reported once, the table holds only a part of the pool, and a
# runner's first report after the subscribe can be lost or late.
WARMUP_S = 35.0


@dataclass(frozen=True, slots=True)
class SlotReport:
    """One runner process's report.

    draining = the runner got the drain signal: it finishes its runs and claims no new one.
    gone = the runner's last report, sent at its exit.
    """

    runner_id: str
    busy: int
    slots: int
    draining: bool = False
    gone: bool = False


@dataclass(frozen=True, slots=True)
class SlotCounts:
    """The sums over the reports the table holds now. A draining runner is not live."""

    live_busy: int
    draining_busy: int
    live_runners: int
    draining_runners: int


def encode_report(report: SlotReport) -> bytes:
    """The wire payload. The runner id is in the subject (`slot_report_subject_for`)."""
    return json.dumps(
        {
            "busy": report.busy,
            "slots": report.slots,
            "draining": report.draining,
            "gone": report.gone,
        }
    ).encode("utf-8")


def _count(value: object) -> int | None:
    # `bool` is an `int` in Python; a count is a non-negative integer and nothing else.
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def decode_report(subject: str, payload: bytes) -> SlotReport | None:  # noqa: PLR0911 - one exit per outcome
    """The report on `subject`, or None when the subject or the payload is not one.

    INVARIANT: never raises. The subject is open to every client of the broker, and one bad
    message must not stop the App's subscription. A missing flag reads as false.
    """
    prefix = f"{SLOT_REPORT_SUBJECT_PREFIX}."
    runner_id = subject.removeprefix(prefix)
    if not subject.startswith(prefix) or not runner_id or "." in runner_id:
        return None
    try:
        body = json.loads(payload.decode("utf-8"))
    except ValueError:  # JSONDecodeError and UnicodeDecodeError are both ValueError
        return None
    if not isinstance(body, dict):
        return None
    busy, slots = _count(body.get("busy")), _count(body.get("slots"))
    draining, gone = body.get("draining", False), body.get("gone", False)
    if (
        busy is None
        or slots is None
        or not isinstance(draining, bool)
        or not isinstance(gone, bool)
    ):
        return None
    return SlotReport(runner_id, busy=busy, slots=slots, draining=draining, gone=gone)


class SlotReportTable:
    """The App's copy of the latest report of each runner, in memory.

    INVARIANT: `counts()` is None unless the subscription that feeds the table has been live for
    the whole warm-up. A None makes the sampler use the broker's count, which is the behaviour
    from before the reports. A partial sum would read low and scale a loaded pool down.
    """

    def __init__(
        self,
        *,
        expiry_s: float = REPORT_EXPIRY_S,
        warmup_s: float = WARMUP_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._expiry_s = expiry_s
        self._warmup_s = warmup_s
        self._clock = clock
        # runner id -> (latest report, the clock time it arrived)
        self._reports: dict[str, tuple[SlotReport, float]] = {}
        # The clock time the subscription started; None while there is no subscription.
        self._listening_since: float | None = None

    def started(self) -> None:
        """The subscription is live from now. Every runner must report again."""
        self._reports.clear()
        self._listening_since = self._clock()

    def stopped(self) -> None:
        """The subscription is lost: the reports can no longer be refreshed."""
        self._reports.clear()
        self._listening_since = None

    def record(self, report: SlotReport) -> None:
        if report.gone:
            self._reports.pop(report.runner_id, None)
            return
        self._reports[report.runner_id] = (report, self._clock())

    def counts(self) -> SlotCounts | None:
        now = self._clock()
        if self._listening_since is None or now - self._listening_since < self._warmup_s:
            return None
        for runner_id in [k for k, (_, at) in self._reports.items() if now - at > self._expiry_s]:
            del self._reports[runner_id]
        live = [r for r, _ in self._reports.values() if not r.draining]
        draining = [r for r, _ in self._reports.values() if r.draining]
        return SlotCounts(
            live_busy=sum(r.busy for r in live),
            draining_busy=sum(r.busy for r in draining),
            live_runners=len(live),
            draining_runners=len(draining),
        )


__all__ = [
    "REPORT_EXPIRY_S",
    "REPORT_INTERVAL_S",
    "WARMUP_S",
    "SlotCounts",
    "SlotReport",
    "SlotReportTable",
    "decode_report",
    "encode_report",
]

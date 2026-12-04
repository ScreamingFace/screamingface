"""A real HubSpot sync run says what it did, in the CronJob's log (OME-1991).

FEATURE: going live needs monitoring. A dry run logs every planned change through its sink, but a
real run logged nothing per person, and its summary line never reached the log at all.

STORY: as the engineer watching the first real runs, I read in the pod log which contact and
card each run created or changed, with HubSpot ids and no email.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scoreboard.crm.decisions import (
    PROP_COUNT,
    PROP_ENTRY,
    PROP_SOTA,
    PROP_SOTA_ENTRY,
    CardState,
)
from scoreboard.crm.port import Contact, CrmBadResponse, CrmError
from scoreboard.hubspot_sync import run_sync
from tests.unit.test_hubspot_sync_job import CONFIG, DUO, NOW, SOLO, FakeSink, _board, _score

pytestmark = pytest.mark.asyncio

LOGGER = "scoreboard.hubspot_sync"
APP = Path(__file__).resolve().parents[2]


def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == LOGGER]


async def test_the_summary_line_reaches_the_log_when_run_as_a_module(tmp_path: Path) -> None:
    # WHY a real `python -m`: the CronJob runs the module that way, where `__name__` is
    # "__main__"; a logger named after `__name__` fell outside the configured `scoreboard` tree,
    # and every INFO line, the run summary included, was dropped in prod.
    database = tmp_path / "summary.sqlite3"
    env = {
        "PATH": "/usr/bin:/bin",
        "SCOREBOARD_DATABASE_URL": f"sqlite://{database}",
        "PYTHONPATH": str(APP / "src"),
    }
    subprocess.run(
        [sys.executable, "-m", "tortoise", "-c", "scoreboard.db.TORTOISE_CONFIG", "migrate"],
        cwd=APP,
        env=env,
        check=True,
        capture_output=True,
        timeout=180,
    )

    result = subprocess.run(
        [sys.executable, "-m", "scoreboard.hubspot_sync"],
        cwd=APP,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert result.returncode == 0, result.stderr
    lines = [line.split(None, 2) for line in result.stderr.splitlines()]
    assert [
        "INFO:",
        LOGGER,
        "hubspot sync: queued=0 skipped=0 sent=0 failed=0 waiting=0 rate_limited=False",
    ] in lines


async def test_a_real_run_logs_each_created_contact_and_card(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", calls=SOLO)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(FakeSink(), CONFIG, now=NOW)

    assert _lines(caplog) == [
        "hubspot sync: created contact c-1",
        "hubspot sync: set last active date 2026-11-10 on contact c-1",
        "hubspot sync: created card new-card for contact c-1 in stage s1, set "
        "sf_leaderboard_url, sf_submission_count",
    ]


async def test_a_real_run_logs_what_changed_on_an_existing_card(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _board("gpqa")
    await _score("ana@uni.edu", spec="r1", day=1, calls=SOLO)
    await _score("ana@uni.edu", benchmark="gpqa", spec="r2", day=2, calls=SOLO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, None)
    sink.cards["c-9"] = [CardState("deal-9", "s1", {PROP_COUNT: "1"}, frozenset())]

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert _lines(caplog) == [
        "hubspot sync: set last active date 2026-11-02 on contact c-9",
        "hubspot sync: card deal-9 for contact c-9: stage s1 -> s2, set "
        f"{PROP_ENTRY}, {PROP_COUNT}",
    ]


async def test_refusals_and_failures_are_logged_without_an_email(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", spec="r1", calls=SOLO)
    await _score("bo@uni.edu", spec="r2", calls=SOLO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, None)
    sink.cards["c-9"] = [CardState("deal-9", "out", {}, frozenset())]
    sink.fail_for["bo@uni.edu"] = CrmError(503)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert _lines(caplog) == [
        "hubspot sync: contact c-9 left alone (dropped_out)",
        "hubspot sync: one submitter failed (hubspot_503), next attempt 2026-11-20T12:05:00+00:00",
    ]


async def test_a_dry_run_does_not_repeat_the_sinks_own_lines(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", calls=SOLO)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(FakeSink(), CONFIG, now=NOW, dry_run=True)

    assert _lines(caplog) == []


async def test_a_last_active_date_already_current_is_not_logged(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", day=1, calls=SOLO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, date(2026, 11, 5))
    sink.cards["c-9"] = [CardState("deal-9", "s1", {PROP_COUNT: "1"}, frozenset())]

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert [write[0] for write in sink.writes] == ["update_card"]
    assert _lines(caplog) == [
        "hubspot sync: card deal-9 for contact c-9: set " + ", ".join(sorted(sink.writes[0][2])),
    ]


class _LastActiveFails(FakeSink):
    async def set_last_active(self, contact_id: str, day: date) -> None:
        raise CrmError(503)


async def test_a_failed_last_active_write_is_logged_as_a_failure_only(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", calls=SOLO)
    sink = _LastActiveFails()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, None)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert _lines(caplog) == [
        "hubspot sync: one submitter failed (hubspot_503), next attempt 2026-11-20T12:05:00+00:00",
    ]


async def test_an_ambiguous_card_is_logged_as_left_alone(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", calls=SOLO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, None)
    sink.cards["c-9"] = [
        CardState("deal-1", "s1", {}, frozenset()),
        CardState("deal-2", "s1", {}, frozenset()),
    ]

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert _lines(caplog) == ["hubspot sync: contact c-9 left alone (ambiguous_card)"]


async def test_a_value_a_person_set_is_kept_and_logged(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    # Spec, "Matching in HubSpot" 3: a hand-typed value is left and `kept_manual_value` logged.
    await _board()
    await _score("ana@uni.edu", calls=SOLO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, date(2026, 11, 30))
    sink.cards["c-9"] = [
        CardState("deal-9", "s1", {PROP_COUNT: "7"}, frozenset({PROP_COUNT})),
    ]

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert _lines(caplog)[0] == f"hubspot sync: card deal-9 kept_manual_value for {PROP_COUNT}"
    assert PROP_COUNT not in sink.writes[-1][2]


class _BadBody(FakeSink):
    async def find_contact(self, email: str) -> Contact | None:
        try:
            raise KeyError("id")
        except KeyError as error:
            raise CrmBadResponse from error


async def test_a_failure_names_its_underlying_cause_type(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("ana@uni.edu", calls=SOLO)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(_BadBody(), CONFIG, now=NOW)

    assert _lines(caplog) == [
        "hubspot sync: one submitter failed (hubspot_bad_response from KeyError), "
        "next attempt 2026-11-20T12:05:00+00:00",
    ]


async def test_a_dry_run_shows_who_would_be_refused_or_fail(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    # Fourth review of #2074: the dry run's reviewer saw only counts, not which contacts.
    await _board()
    await _score("ana@uni.edu", spec="r1", calls=SOLO)
    await _score("bo@uni.edu", spec="r2", calls=SOLO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, None)
    sink.cards["c-9"] = [CardState("deal-9", "out", {}, frozenset())]
    sink.fail_for["bo@uni.edu"] = CrmError(503)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW, dry_run=True)

    assert _lines(caplog) == [
        "hubspot sync: contact c-9 left alone (dropped_out)",
        "hubspot sync: one submitter failed (hubspot_503), next attempt 2026-11-20T12:05:00+00:00",
    ]


async def test_a_protected_sota_entry_keeps_both_sota_fields_and_says_so(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)
    sink = FakeSink()
    sink.contacts["ana@uni.edu"] = Contact("c-9", "Ana", None, date(2026, 11, 30))
    card_values = {PROP_COUNT: "1", PROP_SOTA_ENTRY: "https://x.example/by-hand"}
    sink.cards["c-9"] = [CardState("deal-9", "s1", card_values, frozenset({PROP_SOTA_ENTRY}))]

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(sink, CONFIG, now=NOW)

    assert _lines(caplog) == [
        f"hubspot sync: card deal-9 kept_manual_value for {PROP_SOTA}, {PROP_SOTA_ENTRY}",
        f"hubspot sync: card deal-9 for contact c-9: set {PROP_ENTRY}",
        "hubspot sync: created contact c-2",
        "hubspot sync: set last active date 2026-11-10 on contact c-2",
        "hubspot sync: created card new-card for contact c-2 in stage s1, set "
        f"{PROP_ENTRY}, {PROP_COUNT}",
    ]

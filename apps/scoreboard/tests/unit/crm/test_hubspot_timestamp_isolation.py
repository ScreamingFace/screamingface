"""Ambiguous property-history timestamps fail one contact, never the sync batch (#2074)."""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest

from scoreboard.crm.decisions import PROP_ENTRY, PROP_STAGE
from scoreboard.crm.hubspot import HubSpotSink
from scoreboard.crm.port import CrmBadResponse
from scoreboard.hubspot_sync import run_sync
from tests.unit.crm.test_hubspot_sink import APP_ID, PIPELINE, _entry, _one_card, _sink
from tests.unit.test_hubspot_sync_job import CONFIG, NOW, SOLO, _board, _rows, _score

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    "timestamps",
    [
        ["2026-11-20T10:00:00Z", "2026-11-20T11:00:00"],
        ["2026-11-20T11:00:00", "2026-11-20T10:00:00Z"],
        ["2026-11-20T11:00:00"],
    ],
)
async def test_timezone_free_history_is_a_bad_response(timestamps: list[str]) -> None:
    """Even a single naive timestamp cannot establish that the latest write belongs to us."""
    entries = [_entry("INTEGRATION", APP_ID, stamp) for stamp in timestamps]
    sink, _ = _sink(_one_card({PROP_ENTRY: "previous"}, {PROP_ENTRY: entries}))

    with pytest.raises(CrmBadResponse):
        await sink.sota_cards("501")


async def test_aware_offsets_still_order_history_by_time() -> None:
    """An explicit offset is unambiguous and compares correctly with UTC."""
    entries = [
        _entry("INTEGRATION", APP_ID, "2026-11-20T11:00:00+02:00"),
        _entry("CRM_UI", "user", "2026-11-20T10:00:00Z"),
    ]
    sink, _ = _sink(_one_card({PROP_ENTRY: "previous"}, {PROP_ENTRY: entries}))

    [card] = await sink.sota_cards("501")

    assert card.protected == frozenset({PROP_ENTRY})


def _bad_history_response(request: httpx.Request) -> httpx.Response:
    """Serve existing contacts, one malformed card, and successful writes for the next person."""
    path = request.url.path
    if path.startswith("/crm/v3/objects/contacts/"):
        contact_id = "bad" if "a@" in path else "good"
        return httpx.Response(200, json={"id": contact_id, "properties": {}})
    if path.startswith("/crm/v4/"):
        rows = [{"toObjectId": 11}] if "/bad/" in path else []
        return httpx.Response(200, json={"results": rows})
    if path == "/crm/v3/objects/deals/batch/read":
        response = _one_card(
            {PROP_ENTRY: "previous"},
            {
                PROP_ENTRY: [
                    _entry("INTEGRATION", APP_ID, "2026-11-20T10:00:00Z"),
                    _entry("CRM_UI", "user", "2026-11-20T11:00:00"),
                ]
            },
        )(request)
    else:
        assert (request.method, path) == ("POST", "/crm/v3/objects/deals")
        response = httpx.Response(201, json={"id": "new-good-card"})
    return response


async def test_a_bad_timestamp_does_not_stop_the_next_contact(tortoise_db: None) -> None:
    """Use the real adapter and job to prove the bad contact retries while the next one syncs."""
    await _board()
    bad = await _score("a@example.org", spec="bad-history", calls=SOLO)
    good = await _score("b@example.org", spec="good-history", calls=SOLO)
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """Record all requests so a successful next-contact write is observable."""
        requests.append(request)
        return _bad_history_response(request)

    async with httpx.AsyncClient(
        base_url="https://api.hubapi.com", transport=httpx.MockTransport(respond)
    ) as client:
        sink = HubSpotSink(client, pipeline_id=PIPELINE, app_id=APP_ID)
        summary = await run_sync(sink, CONFIG, now=NOW)

    rows = await _rows()
    failed = rows[bad.id]
    assert (failed.status, failed.reason, failed.attempts, failed.next_attempt_at) == (
        "failed",
        "hubspot_bad_response",
        1,
        NOW + timedelta(minutes=5),
    )
    assert (rows[good.id].status, summary.failed, summary.sent) == ("sent", 1, 1)
    cards = [
        json.loads(request.content)
        for request in requests
        if request.url.path == "/crm/v3/objects/deals"
    ]
    assert len(cards) == 1
    assert cards[0]["associations"][0]["to"] == {"id": "good"}
    assert cards[0]["properties"][PROP_STAGE] == "s1"

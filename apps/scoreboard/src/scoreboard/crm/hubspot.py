"""HubSpot adapter for the CRM port: CRM v3 objects and v4 associations over `httpx`.

FEATURE: OME-1504. Authenticated with the "ScreamingFace Leaderboard sync" private app token
(contacts and deals read/write), which reaches the job's pod from Key Vault and nowhere else.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from functools import wraps
from types import CoroutineType
from typing import Any
from urllib.parse import quote

import httpx

from .decisions import (
    PROP_COUNT,
    PROP_ENTRY,
    PROP_LAST_ACTIVE,
    PROP_SOTA,
    PROP_SOTA_ENTRY,
    PROP_STAGE,
    UNKNOWN_NAME,
    CardState,
)
from .port import Contact, CrmAuthFailed, CrmBadResponse, CrmError, CrmRateLimited

API_BASE_URL = "https://api.hubapi.com"

# HubSpot's source type for a write made through a private app's token; the entry's `sourceId`
# is the app's id. AIDEV-NOTE: confirm both on the dummy record before prod leaves dry run.
SELF_SOURCE_TYPE = "INTEGRATION"

# WHY these: the card fields `card_changes` compares, plus the two that place it.
_CARD_PROPERTIES = ("pipeline", PROP_STAGE, PROP_COUNT, PROP_ENTRY, PROP_SOTA, PROP_SOTA_ENTRY)
_HISTORY_PROPERTIES = (PROP_COUNT, PROP_ENTRY, PROP_SOTA, PROP_SOTA_ENTRY)
# HubSpot's documented association type for deal → contact.
_DEAL_TO_CONTACT = 3
_BATCH_LIMIT = 100


def build_client(token: str, *, timeout: float = 20.0) -> httpx.AsyncClient:
    # INVARIANT: the token lives only in this header; it is never logged or stored.
    return httpx.AsyncClient(
        base_url=API_BASE_URL,
        headers={"Authorization": f"Bearer {token}"},
        timeout=timeout,
    )


def _body(response: httpx.Response) -> dict[str, Any]:
    """The response's JSON object, or `CrmBadResponse` when HubSpot sent something else.

    WHY explicit checks, not a catch-all: a body HubSpot shapes differently is a per-person
    failure with backoff; a bug in our own code must still fail loudly (#2074 review).
    """
    try:
        payload = response.json()
    except ValueError as exc:  # json.JSONDecodeError
        raise CrmBadResponse from exc
    if not isinstance(payload, dict):
        raise CrmBadResponse
    return payload


def _mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise CrmBadResponse
    return value


def _results(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = payload.get("results", [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise CrmBadResponse
    return rows


def _key(payload: Mapping[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise CrmBadResponse
    return str(value)


def _day(raw: object) -> date | None:
    if not raw:
        return None
    if not isinstance(raw, str):
        raise CrmBadResponse
    # WHY [:10]: a date property reads back as "YYYY-MM-DD", and some API paths return it as a
    # midnight timestamp; the day is what both mean.
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise CrmBadResponse from exc


def _contact(payload: Mapping[str, Any]) -> Contact:
    properties = _mapping(payload.get("properties"))
    return Contact(
        id=_key(payload, "id"),
        first_name=properties.get("firstname"),
        last_name=properties.get("lastname"),
        last_active=_day(properties.get(PROP_LAST_ACTIVE)),
    )


def _timestamp(entry: Mapping[str, Any]) -> datetime:
    """Read an ordered history instant; a timezone-free value cannot establish write ownership."""
    raw = str(entry.get("timestamp") or "")
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    # WHY no assumed timezone: a wrong order could let this sync overwrite a person's value.
    if value.utcoffset() is None:
        raise CrmBadResponse
    return value


def _history(value: object) -> dict[str, list[dict[str, Any]]]:
    """A deal's property history: each property's list of entries, checked for shape."""
    history = _mapping(value)
    for entries in history.values():
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise CrmBadResponse
    return history


def _protected(
    properties: Mapping[str, Any], history: Mapping[str, Any], app_id: str | None
) -> frozenset[str]:
    """Filled properties the sync must not overwrite: every one whose newest value is not its own.

    INVARIANT (spec, "Matching in HubSpot" 3): only this private app's own latest write may be
    replaced. A person, a workflow, an import or another integration wins. WHY by timestamp:
    HubSpot does not promise the history's order. WHY fail closed: with no app id configured,
    or no history for a filled value, nothing filled is treated as the sync's own.
    """
    protected: set[str] = set()
    for prop in _HISTORY_PROPERTIES:
        if properties.get(prop) in (None, ""):
            continue
        entries = history.get(prop) or []
        newest = max(entries, key=_timestamp) if entries else None
        own = (
            app_id is not None
            and newest is not None
            and newest.get("sourceType") == SELF_SOURCE_TYPE
            and str(newest.get("sourceId")) == app_id
        )
        if not own:
            protected.add(prop)
    return frozenset(protected)


def _crm_errors[**P, R](
    call: Callable[P, CoroutineType[Any, Any, R]],
) -> Callable[P, CoroutineType[Any, Any, R]]:
    """An httpx error that is not a transport error reaches the job as a `CrmError`.

    WHY: the job handles `CrmError` per submitter (backoff, next person). A redirect loop or a
    body that cannot be decoded otherwise escaped and stopped the whole run at the same person
    every time (third review of #2074). A body of the wrong shape is caught by the explicit
    checks (`_body`, `_results`, `_key`); a bug in our own code is not caught here and stays
    loud (#2074 review, 2026-12-02).
    """

    @wraps(call)
    async def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await call(*args, **kwargs)
        except httpx.HTTPError as exc:
            raise CrmBadResponse from exc

    return wrapped


class HubSpotSink:
    """`CrmSink` over HubSpot's API, limited to one deal pipeline (😱 SOTA)."""

    def __init__(
        self, client: httpx.AsyncClient, *, pipeline_id: str, app_id: str | None = None
    ) -> None:
        self._client = client
        self._pipeline_id = pipeline_id
        # The private app's id: how HubSpot's property history names this sync's own writes.
        self._app_id = app_id

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: object = None,
        params: Mapping[str, str] | None = None,
        allow: frozenset[int] = frozenset(),
    ) -> httpx.Response:
        try:
            response = await self._client.request(method, path, json=json, params=params)
        except httpx.TransportError as exc:
            raise CrmError(None) from exc
        if response.status_code in allow or response.is_success:
            return response
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            raise CrmRateLimited(response.status_code)
        if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            raise CrmAuthFailed(response.status_code)
        raise CrmError(response.status_code)

    @_crm_errors
    async def find_contact(self, email: str) -> Contact | None:
        response = await self._request(
            "GET",
            f"/crm/v3/objects/contacts/{quote(email, safe='')}",
            params={"idProperty": "email", "properties": f"firstname,lastname,{PROP_LAST_ACTIVE}"},
            allow=frozenset({httpx.codes.NOT_FOUND}),
        )
        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        return _contact(_body(response))

    @_crm_errors
    async def create_contact(self, email: str) -> Contact:
        response = await self._request(
            "POST",
            "/crm/v3/objects/contacts",
            json={"properties": {"email": email, "firstname": UNKNOWN_NAME}},
            allow=frozenset({httpx.codes.CONFLICT}),
        )
        if response.status_code == httpx.codes.CONFLICT:
            # WHY: someone created the contact between our lookup and this call; email is unique
            # in HubSpot, so read theirs instead of making a second one.
            existing = await self.find_contact(email)
            if existing is None:
                raise CrmError(httpx.codes.CONFLICT)
            return existing
        return _contact(_body(response))

    @_crm_errors
    async def set_last_active(self, contact_id: str, day: date) -> None:
        await self._request(
            "PATCH",
            f"/crm/v3/objects/contacts/{quote(contact_id, safe='')}",
            json={"properties": {PROP_LAST_ACTIVE: day.isoformat()}},
        )

    async def _deal_ids(self, contact_id: str) -> list[str]:
        ids: list[str] = []
        after: str | None = None
        while True:
            params = {"limit": "500"} | ({"after": after} if after else {})
            response = await self._request(
                "GET",
                f"/crm/v4/objects/contacts/{quote(contact_id, safe='')}/associations/deals",
                params=params,
            )
            payload = _body(response)
            ids.extend(_key(row, "toObjectId") for row in _results(payload))
            after = _mapping(_mapping(payload.get("paging")).get("next")).get("after")
            if not after:
                return ids

    @_crm_errors
    async def sota_cards(self, contact_id: str) -> list[CardState]:
        ids = await self._deal_ids(contact_id)
        cards: list[CardState] = []
        for start in range(0, len(ids), _BATCH_LIMIT):
            response = await self._request(
                "POST",
                "/crm/v3/objects/deals/batch/read",
                json={
                    "inputs": [{"id": deal_id} for deal_id in ids[start : start + _BATCH_LIMIT]],
                    "properties": list(_CARD_PROPERTIES),
                    "propertiesWithHistory": list(_HISTORY_PROPERTIES),
                },
            )
            for row in _results(_body(response)):
                properties = _mapping(row.get("properties"))
                # INVARIANT: only the 😱 SOTA pipeline; a person's grant or fundraising deals are
                # never read as their card.
                if properties.get("pipeline") != self._pipeline_id:
                    continue
                cards.append(
                    CardState(
                        id=_key(row, "id"),
                        stage_id=properties.get(PROP_STAGE) or "",
                        values=properties,
                        protected=_protected(
                            properties, _history(row.get("propertiesWithHistory")), self._app_id
                        ),
                    )
                )
        return cards

    @_crm_errors
    async def create_card(self, contact_id: str, properties: Mapping[str, str]) -> str:
        response = await self._request(
            "POST",
            "/crm/v3/objects/deals",
            json={
                "properties": {**properties, "pipeline": self._pipeline_id},
                "associations": [
                    {
                        "to": {"id": contact_id},
                        "types": [
                            {
                                "associationCategory": "HUBSPOT_DEFINED",
                                "associationTypeId": _DEAL_TO_CONTACT,
                            }
                        ],
                    }
                ],
            },
        )
        return _key(_body(response), "id")

    @_crm_errors
    async def update_card(self, card_id: str, properties: Mapping[str, str]) -> None:
        if not properties:
            return
        await self._request(
            "PATCH",
            f"/crm/v3/objects/deals/{quote(card_id, safe='')}",
            json={"properties": dict(properties)},
        )

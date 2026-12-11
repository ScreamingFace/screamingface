"""The SyftHub token of one Client and the URL4-Auth-Token header that carries it.

FEATURE: SyftHub sources (docs/spec/2026-12-03-syfthub-search-route.md, D15 and D17.1; plan PD57
and PD58). `connect("syfthub", api_key=...)` keeps the caller's token in the Client, in memory, as
plain text (owner rule). The client makes the header of D6 from it for a request that can read a
source.

WHY a header and not the recipe text: the Engine keeps the recipe text in logs, frames and Run
rows. It reads the header one time at its boundary (url4 spec, Part H, section 31).

INVARIANT: no error text and no text form of this module holds a part of a token. The Engine is
the authority for the header: this module checks only what it needs to make a well-formed value.

This module makes no request. It reads one environment variable at connect time.
"""

from __future__ import annotations

import base64
import json
import os
import re
from typing import Final

from screamingface._client_connections import _validate_auth_method
from screamingface.connections import Connection

SOURCE_AUTH_HEADER: Final = "URL4-Auth-Token"
SYFTHUB_PROVIDER: Final = "syfthub"
# WHY: the default Hub of the Engine, spec D12.
SYFTHUB_HOST: Final = "syfthub.openmined.org"
SYFTHUB_HOST_ENV: Final = "SCREAMINGFACE_SYFTHUB_HOST"

# WHY this set: the header value is `<host>:<payload>` and the Engine splits it at the last
# colon. A host can have a port or be an IPv6 literal. A scheme or a path is a URL, not a host.
_HOST: Final = re.compile(r"[A-Za-z0-9._\[\]:-]+")


def source_auth(host: str, token: str) -> str:
    """The URL4-Auth-Token value of ``token`` for the Hub at ``host`` (spec D6.2).

    Raises:
        ValueError: ``host`` is not a host, or ``token`` is blank.
    """

    if not _HOST.fullmatch(host):
        raise ValueError(
            "the SyftHub host must be a host with no scheme and no path, "
            "for example 'syfthub.openmined.org'"
        )
    if not token.strip():
        raise ValueError("the SyftHub token must not be blank")
    return _header(host, token)


def hub_host() -> str:
    """The Hub host of the header: SCREAMINGFACE_SYFTHUB_HOST when it is set, else
    syfthub.openmined.org (PD58, the pattern of SCREAMINGFACE_ENGINE_URL).

    Raises:
        ValueError: the variable is set and its value is not a host. The text names the variable.
    """

    value = os.environ.get(SYFTHUB_HOST_ENV)
    if value is None:
        return SYFTHUB_HOST
    if not _HOST.fullmatch(value):
        raise ValueError(
            f"{SYFTHUB_HOST_ENV} must be a host with no scheme and no path, "
            "for example 'syfthub.openmined.org'"
        )
    return value


class SourceConnection:
    """The SyftHub connection of one Client (PD57): the header value, or None.

    INVARIANT: in memory only; no text form shows the value.
    """

    __slots__ = ("_auth",)

    def __init__(self) -> None:
        self._auth: str | None = None

    def connect(self, api_key: object, method: object) -> Connection:
        """Keep the token; send no request. Raises ValueError or TypeError for a wrong value."""

        _validate_auth_method(method)
        if method == "oauth":
            raise ValueError('SyftHub has no OAuth: use connect("syfthub", api_key=...)')
        if api_key is None:
            raise ValueError("api_key is required: give your SyftHub token")
        if not isinstance(api_key, str):
            raise TypeError("api_key must be a str")
        auth = source_auth(hub_host(), api_key)
        # WHY last: a refused connect keeps the token of before.
        self._auth = auth
        return _connection(connected=True)

    def disconnect(self) -> Connection:
        """Remove the token. A second call raises nothing."""

        self._auth = None
        return _connection(connected=False)

    def header(self) -> str | None:
        """The URL4-Auth-Token value, or None with no connection."""

        return self._auth

    def __repr__(self) -> str:
        return f"SourceConnection(connected={self._auth is not None})"


def _connection(*, connected: bool) -> Connection:
    return Connection(
        provider=SYFTHUB_PROVIDER,
        display_name="SyftHub",
        auth_methods=("api_key",),
        status="connected" if connected else "not_connected",
        auth_method="api_key" if connected else None,
        account_label=None,
    )


def _header(host: str, token: str) -> str:
    payload = {
        "target_identity": host,
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": token,
    }
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    # WHY no padding: the Engine reads the payload with or without it, and "=" adds nothing.
    return f"{host}:{base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')}"


__all__ = [
    "SOURCE_AUTH_HEADER",
    "SYFTHUB_HOST",
    "SYFTHUB_HOST_ENV",
    "SYFTHUB_PROVIDER",
    "SourceConnection",
    "hub_host",
    "source_auth",
]

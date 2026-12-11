"""The URL4-Auth-Token header: a caller's source credential for the SyftHub route.

FEATURE: the SyftHub route `/syfthub` (spec D6). A caller sends one Hub token for one SyftHub
source in the `URL4-Auth-Token` header, as `<host>:<base64url JSON payload>`. This module parses
that header into `{host: token}`. The route uses the token whose host is its configured Hub host.

WHY the header and not the expression text: the expression text is stored in Run rows, logs and
frames, so a token written into it would be kept in all three. A header is read once at the
boundary and carried on the request scope instead.

INVARIANT: the token is plain text (owner decision N5). There is no encryption in v1 (spec D6.3),
and no refusal text holds a part of the header value: the error texts name the header and the
rule that failed, never the value, the host or the payload.

The module also owns the JSON form of the mapping, for the run env key and the Run row (plan PD8,
PD10), and the one request header reader that every entry point uses. It also owns the route name
and the two credential codes, so modules that cannot import the route share them.

This module imports only the standard library and `job_env` (the env key name). It knows nothing of
the URL4 engine, the world or the REST boundary, so every entry point can share one reader.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from typing import Final, Literal, Protocol, cast, runtime_checkable

from screamingface_engine import job_env

SOURCE_AUTH_HEADER = "URL4-Auth-Token"
# The route that reads the credential. WHY the name is here and not in `world/syfthub_source.py`:
# `world/source_flow.py` also names the route (spec D14), and it must not import the SyftHub SDK.
SYFTHUB_ROUTE = "/syfthub"
# The two codes of a SyftHub credential refusal (spec D4). WHY here and not only in
# `world/syfthub_source.py`: `world/refused_key_stop.py` stops a benchmark run on them (plan PD29)
# and must not import the route module, which imports url4 and the SyftHub SDK.
SYFTHUB_CREDENTIAL_MISSING: Final = "syfthub_credential_missing"
SYFTHUB_CREDENTIAL_REFUSED: Final = "syfthub_credential_refused"
SyftHubCredentialCode = Literal["syfthub_credential_missing", "syfthub_credential_refused"]
# INVARIANT: the limit counts the whole header value in UTF-8 bytes, after its ends are stripped.
MAX_HEADER_BYTES = 8192

_SENT_ONCE = f"the {SOURCE_AUTH_HEADER} header must be sent once"
_TOO_LARGE = f"the {SOURCE_AUTH_HEADER} header must be at most {MAX_HEADER_BYTES} bytes"
# WHY one entry: v1 names one SyftHub source per request. A list would need its own rules for
# duplicate hosts, and no caller needs it yet.
_ONE_ENTRY = f"the {SOURCE_AUTH_HEADER} header must hold one entry"
_SHAPE = f"the {SOURCE_AUTH_HEADER} header must be <host>:<base64url payload>"
_PAYLOAD = f"the {SOURCE_AUTH_HEADER} payload must be a base64url JSON object"
_IDENTITY = f"the {SOURCE_AUTH_HEADER} target_identity must equal its host"
_TARGET_TYPE = f"the {SOURCE_AUTH_HEADER} target_type must be http_source"
_CREDENTIAL_TYPE = f"the {SOURCE_AUTH_HEADER} credential_type must be Bearer"
_CREDENTIAL_VALUE = f"the {SOURCE_AUTH_HEADER} credential_value must be non-empty text"
_STORED = "the source credentials must be a JSON object of host to non-empty token text"


class SourceCredentialError(ValueError):
    """The caller's URL4-Auth-Token header is malformed.

    The REST boundary maps it to 400 `malformed_header`. INVARIANT: its text never holds a part
    of the header value.
    """


def parse_source_credentials(values: Sequence[str]) -> dict[str, str]:
    """The sources a request names, as `{host in lower case: token}`.

    `values` is every value of the header in the request, so a repeated header is refused rather
    than having one of its values picked. No header gives an empty mapping, not an error.

    Raises:
        SourceCredentialError: the header is malformed (see the module docstring for the rules).
    """
    if not values:
        return {}
    if len(values) != 1:
        raise SourceCredentialError(_SENT_ONCE)
    host, payload = _split(values[0])
    return {host.lower(): _credential_value(host, payload)}


def source_credentials_to_json(credentials: Mapping[str, str] | None) -> str | None:
    """The compact JSON form of a credential mapping, with sorted keys; None when there is none.

    WHY one form: the run env key and the Run row must hold the same bytes for the same mapping, so
    one encoder serves both.
    """
    if not credentials:
        return None
    return json.dumps(dict(credentials), sort_keys=True, separators=(",", ":"))


def source_credentials_from_json(text: str | None) -> dict[str, str]:
    """The credential mapping a JSON form holds. Absent or blank text is no credential.

    INVARIANT: the error text holds no part of the value. A refused value is a token, and it must
    never reach a log or a response body.

    Raises:
        ValueError: the text is not a JSON object of host to non-empty token text.
    """
    if text is None or not text.strip():
        return {}
    try:
        decoded = json.loads(text)
    except ValueError:
        raise ValueError(_STORED) from None
    if not isinstance(decoded, dict):
        raise ValueError(_STORED)
    credentials: dict[str, str] = {}
    for host, token in cast(dict[object, object], decoded).items():
        if not isinstance(host, str) or not host or not isinstance(token, str) or not token.strip():
            raise ValueError(_STORED)
        credentials[host] = token
    return credentials


def source_credentials_to_env(credentials: Mapping[str, str] | None) -> dict[str, str]:
    """The Job env key that carries a credential mapping; nothing when there is none."""
    text = source_credentials_to_json(credentials)
    if text is None:
        return {}
    return {job_env.SOURCE_CREDENTIALS: text}


def source_credentials_from_env(env: Mapping[str, str]) -> dict[str, str]:
    """The credential mapping a run's environment carries. Absent key is no credential.

    Raises:
        ValueError: the stored value is malformed. The text names the key and never the value.
    """
    try:
        return source_credentials_from_json(env.get(job_env.SOURCE_CREDENTIALS))
    except ValueError:
        raise ValueError(f"{job_env.SOURCE_CREDENTIALS}: {_STORED}") from None


@runtime_checkable
class MultiValueHeaders(Protocol):
    """The shape of a Starlette `Headers`, which gives every value of a repeated header."""

    def getlist(self, key: str) -> list[str]: ...


def source_credentials_from_headers(
    headers: Mapping[str, str] | MultiValueHeaders,
) -> dict[str, str]:
    """THE reader of the `URL4-Auth-Token` request header, for every entry point.

    WHY one reader: a request carries the header once or not at all. A Starlette request gives
    every value, so a repeated header is refused (PD5) rather than having one value picked. A plain
    mapping (a test, or a caller that folded its headers) is matched without letter case.

    Raises:
        SourceCredentialError: the header is malformed (see the module docstring for the rules).
    """
    if isinstance(headers, MultiValueHeaders):
        return parse_source_credentials(headers.getlist(SOURCE_AUTH_HEADER))
    # WHY every key: HTTP names have no letter case, and two spellings in one mapping are one
    # header sent twice, so they are refused like a repeat (PD5).
    wanted = SOURCE_AUTH_HEADER.lower()
    return parse_source_credentials([v for k, v in headers.items() if k.lower() == wanted])


def _split(value: str) -> tuple[str, dict[str, object]]:
    """The header's host and its decoded payload. The split is at the LAST colon.

    WHY the last colon: a host may carry a port (`hub.test:8443`), and the base64url payload never
    holds a colon, so the payload is always the text after the final one.
    """
    text = value.strip()
    if len(text.encode("utf-8")) > MAX_HEADER_BYTES:
        raise SourceCredentialError(_TOO_LARGE)
    if "," in text:
        raise SourceCredentialError(_ONE_ENTRY)
    host, sep, encoded = text.rpartition(":")
    if not sep or not host or not encoded:
        raise SourceCredentialError(_SHAPE)
    return host, _payload(encoded)


def _payload(encoded: str) -> dict[str, object]:
    """The base64url payload as a JSON object. Padding is optional.

    INVARIANT: `validate=True` refuses a character outside the alphabet. Without it, base64 drops
    such a character silently and decodes a different payload.

    WHY `from None`: a logged traceback must not print the decode error, which can quote the input.
    """
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise SourceCredentialError(_PAYLOAD) from None
    if not isinstance(payload, dict):
        raise SourceCredentialError(_PAYLOAD)
    return cast(dict[str, object], payload)


def _credential_value(host: str, payload: dict[str, object]) -> str:
    """The token the payload names for this host. Keys other than the four read here are ignored.

    WHY the identity check: a token is sent only to the host it was issued for, so a payload
    that names another host is refused, whatever host the header prefix names.
    """
    identity = payload.get("target_identity")
    if not isinstance(identity, str) or identity.lower() != host.lower():
        raise SourceCredentialError(_IDENTITY)
    if payload.get("target_type") != "http_source":
        raise SourceCredentialError(_TARGET_TYPE)
    if payload.get("credential_type") != "Bearer":
        raise SourceCredentialError(_CREDENTIAL_TYPE)
    value = payload.get("credential_value")
    if not isinstance(value, str) or value.strip() == "":
        raise SourceCredentialError(_CREDENTIAL_VALUE)
    return value


__all__ = [
    "MAX_HEADER_BYTES",
    "MultiValueHeaders",
    "SOURCE_AUTH_HEADER",
    "SYFTHUB_CREDENTIAL_MISSING",
    "SYFTHUB_CREDENTIAL_REFUSED",
    "SYFTHUB_ROUTE",
    "SourceCredentialError",
    "SyftHubCredentialCode",
    "parse_source_credentials",
    "source_credentials_from_env",
    "source_credentials_from_headers",
    "source_credentials_from_json",
    "source_credentials_to_env",
    "source_credentials_to_json",
]

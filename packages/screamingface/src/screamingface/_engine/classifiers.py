"""The private strict reader of the Engine's fresh C17 classifier catalogue."""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import NoReturn, cast

import httpx

from screamingface._engine.catalog import _unreachable
from screamingface.errors import AuthenticationError, PlanningError

_PATH = "/v1/classifiers"
_LABEL = "classifier catalogue"
_ENVELOPE_KEYS = frozenset({"object", "data"})
_ROW_KEYS = frozenset({"id", "input_contracts", "limits"})
_LIMITS_CONTRACT = "classifier-limits-v1"
_MAX_LIMIT = 2147483647
_TEXT_MAXIMA = {
    "max_labels": _MAX_LIMIT,
    "max_label_bytes": _MAX_LIMIT,
    "max_text_chars": _MAX_LIMIT,
}
# WHY these exact choice maxima: the SDK must admit only rows the Engine's C7 reader admits; the
# broader integer range in the wire prose is not the executable choice-input contract.
_CHOICE_MAXIMA = {
    "max_labels": 32,
    "max_label_bytes": 64,
    "max_text_chars": _MAX_LIMIT,
    "max_options": 32,
    "max_description_chars": 1024,
    "max_instructions_chars": 4096,
}
_CONTRACTS = (("text",), ("choice",), ("text", "choice"))


@dataclass(frozen=True, slots=True)
class ClassifierInfo:
    """One usable caller-visible classifier row, immutable after the read."""

    id: str
    input_contracts: tuple[str, ...]
    limits: Mapping[str, int | str] | None


class ClassifierCatalog:
    """Synchronous private reader bound to one Client's Engine GET seam."""

    def __init__(self, get: Callable[[str], httpx.Response], engine_url: str) -> None:
        self._get = get
        self._engine_url = engine_url

    def read(self) -> tuple[ClassifierInfo, ...]:
        """Read the caller's currently usable classifiers without caching."""

        try:
            response = self._get(_PATH)
        except httpx.HTTPError as exc:
            _unreachable(self._engine_url, _LABEL, exc)
        return _response(response)


class AsyncClassifierCatalog:
    """Asynchronous twin of :class:`ClassifierCatalog`."""

    def __init__(self, get: Callable[[str], Awaitable[httpx.Response]], engine_url: str) -> None:
        self._get = get
        self._engine_url = engine_url

    async def read(self) -> tuple[ClassifierInfo, ...]:
        """Read the caller's currently usable classifiers without caching."""

        try:
            response = await self._get(_PATH)
        except httpx.HTTPError as exc:
            _unreachable(self._engine_url, _LABEL, exc)
        return _response(response)


def decode_classifier_catalog(body: bytes) -> tuple[ClassifierInfo, ...]:
    """Decode one closed C17 document, omitting unusable and repeated-ID rows."""

    try:
        # INVARIANT: match the Engine's byte boundary. `json.loads(bytes)` otherwise auto-detects
        # UTF-16/32 and accepts malformed UTF-8 surrogate bytes through its internal decoder.
        document = json.loads(
            body.decode("utf-8"),
            parse_constant=_refuse_constant,
            parse_float=_finite,
            object_pairs_hook=_without_repeated_keys,
        )
    except (ValueError, RecursionError) as exc:
        raise _invalid("is not strict JSON") from exc
    if (
        not isinstance(document, dict)
        or document.keys() != _ENVELOPE_KEYS
        or document["object"] != "list"
        or not isinstance(document["data"], list)
    ):
        raise _invalid("must hold exactly object='list' and data as a list")
    return _rows(document["data"])


def _rows(data: list[object]) -> tuple[ClassifierInfo, ...]:
    # INVARIANT: count every object row's string ID before validation. A valid copy never survives
    # beside an unusable copy, because the Engine omits every occurrence of a duplicate identity.
    counts = Counter(
        row.get("id") for row in data if isinstance(row, dict) and isinstance(row.get("id"), str)
    )
    kept: list[ClassifierInfo] = []
    for row in data:
        decoded = _row(row)
        if decoded is not None and counts[decoded.id] == 1:
            kept.append(decoded)
    return tuple(kept)


def _row(value: object) -> ClassifierInfo | None:
    if not isinstance(value, dict) or value.keys() != _ROW_KEYS:
        return None
    id_ = value["id"]
    raw_contracts = value["input_contracts"]
    contracts = tuple(raw_contracts) if isinstance(raw_contracts, list) else ()
    limits = _limits(contracts, value["limits"])
    if (
        not isinstance(id_, str)
        or not id_
        or contracts not in _CONTRACTS
        or isinstance(limits, _Unusable)
    ):
        return None
    return ClassifierInfo(id_, contracts, limits)


class _Unusable:
    pass


_UNUSABLE = _Unusable()


def _limits(
    contracts: tuple[object, ...], value: object
) -> Mapping[str, int | str] | None | _Unusable:
    if value is None:
        return None if contracts == ("text",) else _UNUSABLE
    maxima = _CHOICE_MAXIMA if "choice" in contracts else _TEXT_MAXIMA
    limits = cast("dict[str, object]", value) if isinstance(value, dict) else {}
    valid = (
        limits.keys() == {"contract", *maxima}
        and limits["contract"] == _LIMITS_CONTRACT
        and all(_limit(limits[key], maximum) for key, maximum in maxima.items())
        and (
            "max_options" not in maxima
            or cast("int", limits["max_options"]) <= cast("int", limits["max_labels"])
        )
    )
    if not valid:
        return _UNUSABLE
    return MappingProxyType(cast("dict[str, int | str]", limits))


def _limit(value: object, maximum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= maximum


def _response(response: httpx.Response) -> tuple[ClassifierInfo, ...]:
    if response.status_code in {401, 403}:
        raise AuthenticationError(
            f"SF Engine authentication is required for {_LABEL}",
            code="authentication_required",
            status=response.status_code,
            permanent=True,
        )
    if not response.is_success:
        raise PlanningError(
            f"Could not load the SF Engine {_LABEL}: HTTP {response.status_code}",
            code="engine_contract_error",
            status=response.status_code,
            permanent=response.status_code < 500,
        )
    return decode_classifier_catalog(response.content)


def _without_repeated_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("JSON object repeats a key")
    return document


def _refuse_constant(value: str) -> NoReturn:
    raise ValueError(f"{value} is not valid JSON")


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("JSON number is not finite")
    return value


def _invalid(reason: str) -> PlanningError:
    return PlanningError(
        f"SF Engine classifier catalogue document {reason}",
        code="engine_contract_error",
        permanent=True,
        details={"path": _PATH},
    )


__all__ = [
    "AsyncClassifierCatalog",
    "ClassifierCatalog",
    "ClassifierInfo",
    "decode_classifier_catalog",
]

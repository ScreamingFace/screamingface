"""Streaming authority for Candidate result v1/v2 partition and v2 raw rules."""

from __future__ import annotations

import codecs
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import BinaryIO, Literal

from screamingface.errors import ExecutionError

V1 = "screamingface.candidate-result.v1"
V2 = "screamingface.candidate-result.v2"
type ResultContract = Literal[
    "screamingface.candidate-result.v1", "screamingface.candidate-result.v2"
]

_ROOT = "root"
_CASES = "cases"
_CASE = "case"
_ATTEMPTS = "attempts"
_ATTEMPT = "attempt"
_OPERATIONS = "operations"
_OPERATION = "operation"
_OTHER = "other"
_MISSING = object()


class ResultContractError(ExecutionError):
    """A stored Candidate body violates its selected result contract."""


@dataclass(frozen=True, slots=True)
class ResultProfile:
    contract: ResultContract
    has_router: bool


class _StrictUtf8:
    """Validate UTF-8 without changing the bytes that ijson receives."""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream
        self._decoder = codecs.getincrementaldecoder("utf-8")("strict")
        self._started = False

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return self._stream.read(0)
        chunk = self._stream.read(size)
        if chunk and not self._started:
            self._started = True
            if chunk.startswith(codecs.BOM_UTF8):
                raise ResultContractError(
                    "Candidate result v2 must not start with a byte order mark"
                )
        try:
            self._decoder.decode(chunk, final=not chunk)
        except UnicodeDecodeError as exc:
            raise ResultContractError("Candidate result v2 must be strict UTF-8") from exc
        return chunk


def profile_stream(  # noqa: C901, PLR0912, PLR0915 - F13 requires one allocation-bounded hot loop
    stream: BinaryIO,
) -> ResultProfile:
    """Read one whole disk body and return its authoritative contract and Router presence."""

    import ijson

    source = _StrictUtf8(stream)
    names: list[set[str] | None] = []
    schema: object = _MISSING
    repeated = False
    nonfinite = False
    root_router = False
    possible_operation_router = False
    try:
        events = iter(ijson.basic_parse(source, use_float=False))
        first = next(events)
        if first[0] != "start_map":
            raise ResultContractError("Candidate result must be one JSON object")
        names.append(set())
        for event, value in events:
            if event == "map_key":
                seen = names[-1]
                assert seen is not None
                repeated = repeated or value in seen
                seen.add(value)
                if len(names) == 1 and value == "schema":
                    schema = _schema_value(events)
                elif len(names) == 1 and value == "router_definitions":
                    root_router = True
                elif value == "router":
                    possible_operation_router = True
            elif event == "start_map":
                names.append(set())
            elif event == "start_array":
                names.append(None)
            elif event in {"end_map", "end_array"}:
                names.pop()
            elif event == "number" and isinstance(value, Decimal):
                nonfinite = nonfinite or _decimal_nonfinite(value)
    except ResultContractError:
        raise
    except (ijson.JSONError, InvalidOperation, OverflowError, StopIteration, ValueError) as exc:
        raise ResultContractError("Candidate result must be strict JSON") from exc

    if names:
        raise ResultContractError("Candidate result JSON is incomplete")
    contract = _contract(schema)
    has_router = root_router or (possible_operation_router and _has_operation_router(stream))
    if contract == V2:
        _require_v2_profile(repeated, nonfinite, has_router)
    elif has_router:
        raise ResultContractError("Candidate result v1 must not contain Router fields")
    return ResultProfile(contract, has_router)


def _schema_value(events: Iterator[tuple[str, object]]) -> object:
    event, value = next(events)
    if event in {"start_map", "start_array", "end_map", "end_array", "map_key"}:
        raise ResultContractError("SF Engine Candidate result schema is unsupported")
    return value


def _has_operation_router(stream: BinaryIO) -> bool:
    """Resolve a rare written ``router`` key without taxing the common hot loop."""

    import ijson

    stream.seek(0)
    events = iter(ijson.basic_parse(stream, use_float=False))
    if next(events)[0] != "start_map":
        return False
    roles = [_ROOT]
    kinds: list[Literal["map", "array"]] = ["map"]
    children = [_OTHER]
    for event, value in events:
        if event == "map_key":
            role = roles[-1]
            if role == _OPERATION and value == "router":
                return True
            children[-1] = _child_role(role, str(value))
        elif event in {"start_map", "start_array"}:
            role = children[-1] if kinds[-1] == "map" else _item_role(roles[-1])
            roles.append(role)
            kinds.append("map" if event == "start_map" else "array")
            children.append(_OTHER)
        elif event in {"end_map", "end_array"}:
            roles.pop()
            kinds.pop()
            children.pop()
    return False


def _decimal_nonfinite(value: Decimal) -> bool:
    try:
        return not math.isfinite(float(value))
    except (InvalidOperation, OverflowError, ValueError):
        return True


def _require_v2_profile(repeated: bool, nonfinite: bool, has_router: bool) -> None:
    if repeated:
        raise ResultContractError("Candidate result v2 must not repeat object member names")
    if nonfinite:
        raise ResultContractError("Candidate result v2 must contain only finite numbers")
    if not has_router:
        raise ResultContractError("Candidate result v2 must contain Router data")


def decode_inline(body: str) -> object:
    """Decode one in-memory result without tightening Router-free v1 JSON behavior."""

    import json

    try:
        written = json.loads(body, object_pairs_hook=_Pairs)
    except (json.JSONDecodeError, RecursionError):
        raise
    collapsed = _collapse(written)
    schema = _last_member(written, "schema") if isinstance(written, _Pairs) else _MISSING
    contract = _contract(_collapse(schema))
    has_router = _has_router(written)
    if contract == V2:
        try:
            raw = body.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ResultContractError("Candidate result v2 must be strict UTF-8") from exc
        profile = profile_stream(BytesIO(raw))
        assert profile.contract == V2
        _validate_strings(collapsed)
    elif has_router:
        raise ResultContractError("Candidate result v1 must not contain Router fields")
    return collapsed


class _Pairs(list[tuple[str, object]]):
    pass


def _collapse(value: object) -> object:
    if isinstance(value, _Pairs):
        return {key: _collapse(item) for key, item in value}
    if isinstance(value, list):
        return [_collapse(item) for item in value]
    return value


def _last_member(value: _Pairs, name: str) -> object:
    selected: object = _MISSING
    for key, item in value:
        if key == name:
            selected = item
    return selected


def _members(value: object, name: str) -> list[object]:
    return [item for key, item in value if key == name] if isinstance(value, _Pairs) else []


def _has_router(root: object) -> bool:
    if not isinstance(root, _Pairs):
        return False
    cases = (case for value in _members(root, "cases") if isinstance(value, list) for case in value)
    return bool(_members(root, "router_definitions")) or any(
        _case_has_router(case) for case in cases
    )


def _case_has_router(case: object) -> bool:
    direct = _operations_have_router(_members(case, "operations"))
    attempts = (
        attempt
        for value in _members(case, "attempts")
        if isinstance(value, list)
        for attempt in value
    )
    return direct or any(
        _operations_have_router(_members(attempt, "operations")) for attempt in attempts
    )


def _operations_have_router(values: Sequence[object]) -> bool:
    return any(
        isinstance(operations, list)
        and any(
            isinstance(operation, _Pairs) and bool(_members(operation, "router"))
            for operation in operations
        )
        for operations in values
    )


def _contract(value: object) -> ResultContract:
    if value is _MISSING or value == V1:
        return V1
    if value == V2:
        return V2
    raise ResultContractError("SF Engine Candidate result schema is unsupported")


def _child_role(role: str, key: str) -> str:
    return {
        (_ROOT, "cases"): _CASES,
        (_CASE, "operations"): _OPERATIONS,
        (_CASE, "attempts"): _ATTEMPTS,
        (_ATTEMPT, "operations"): _OPERATIONS,
    }.get((role, key), _OTHER)


def _item_role(role: str) -> str:
    return {
        _CASES: _CASE,
        _ATTEMPTS: _ATTEMPT,
        _OPERATIONS: _OPERATION,
    }.get(role, _OTHER)


def _validate_strings(value: object) -> None:
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ResultContractError("Candidate result v2 has an unpaired surrogate") from exc
    elif isinstance(value, Mapping):
        for key, item in value.items():
            _validate_strings(key)
            _validate_strings(item)
    elif isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        for item in value:
            _validate_strings(item)


__all__ = [
    "V1",
    "V2",
    "ResultContract",
    "ResultContractError",
    "ResultProfile",
    "decode_inline",
    "profile_stream",
]

"""The private SDK reader of the Engine's fresh C17 classifier catalogue."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import FrozenInstanceError
from typing import cast

import httpx
import pytest

import screamingface as sf
from screamingface._engine.classifiers import (
    AsyncClassifierCatalog,
    ClassifierCatalog,
    ClassifierInfo,
    decode_classifier_catalog,
)
from screamingface.errors import AuthenticationError, EngineUnavailableError, PlanningError

_BASE = "https://engine.example"
_PATH = "/v1/classifiers"
_UNREACHABLE = "unreachable"
_MAX = 2147483647
_TEXT_LIMITS = {
    "contract": "classifier-limits-v1",
    "max_labels": _MAX,
    "max_label_bytes": _MAX,
    "max_text_chars": _MAX,
}
_CHOICE_LIMITS = {
    "contract": "classifier-limits-v1",
    "max_labels": 32,
    "max_label_bytes": 64,
    "max_text_chars": _MAX,
    "max_options": 32,
    "max_description_chars": 1024,
    "max_instructions_chars": 4096,
}

type _Answer = httpx.Response | str


def _row(
    id_: object = "classifier-a",
    contracts: object = ["text"],
    limits: object = None,
    **extra: object,
) -> dict[str, object]:
    return {"id": id_, "input_contracts": contracts, "limits": limits, **extra}


def _document(rows: object) -> bytes:
    return json.dumps({"object": "list", "data": rows}, separators=(",", ":")).encode()


def _response(rows: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=_document(rows))


def _engine(answers: list[_Answer], seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = answers.pop(0)
        if isinstance(answer, str):
            raise httpx.ConnectError(answer, request=request)
        return answer

    return httpx.MockTransport(handler)


async def _async_reads(
    transport: httpx.MockTransport,
    count: int,
    constructed: Callable[[], None],
) -> list[tuple[ClassifierInfo, ...]]:
    async with sf.AsyncClient(engine_url=_BASE, http_transport=transport) as client:
        reader = AsyncClassifierCatalog(client._http_get, client._engine_url)
        constructed()
        return [await reader.read() for _ in range(count)]


def _reads(
    answers: Sequence[_Answer], *, asynchronous: bool
) -> tuple[list[tuple[ClassifierInfo, ...]], list[httpx.Request]]:
    seen: list[httpx.Request] = []
    transport = _engine(list(answers), seen)

    def constructed() -> None:
        assert seen == []

    if asynchronous:
        return asyncio.run(_async_reads(transport, len(answers), constructed)), seen
    with sf.Client(engine_url=_BASE, http_transport=transport) as client:
        reader = ClassifierCatalog(client._http_get, client._engine_url)
        constructed()
        return [reader.read() for _ in answers], seen


_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


@_TWINS
def test_sync_and_async_classifier_catalog_read_strict_rows_fresh(asynchronous: bool) -> None:
    first = _row("first", ["text"], None)
    second = _row("second", ["choice"], _CHOICE_LIMITS)

    reads, seen = _reads([_response([first]), _response([second])], asynchronous=asynchronous)

    assert [[row.id for row in read] for read in reads] == [["first"], ["second"]]
    assert [(request.method, request.url.path, request.url.query) for request in seen] == [
        ("GET", _PATH, b""),
        ("GET", _PATH, b""),
    ]
    assert all("X-Profile" not in request.headers for request in seen)


def test_valid_rows_are_frozen_and_kept_in_source_order() -> None:
    rows = [
        _row("text-null", ["text"], None),
        _row("omitted", ["choice"], None),
        _row("text", ["text"], _TEXT_LIMITS),
        _row("choice", ["choice"], _CHOICE_LIMITS),
        _row("both", ["text", "choice"], _CHOICE_LIMITS),
    ]

    decoded = decode_classifier_catalog(_document(rows))

    assert [row.id for row in decoded] == ["text-null", "text", "choice", "both"]
    assert decoded[0].input_contracts == ("text",)
    assert decoded[0].limits is None
    assert decoded[-1].input_contracts == ("text", "choice")
    assert dict(decoded[-1].limits or {}) == _CHOICE_LIMITS
    with pytest.raises(FrozenInstanceError):
        setattr(decoded[0], "id", "changed")
    with pytest.raises(TypeError):
        assert decoded[-1].limits is not None
        cast("dict[str, int | str]", decoded[-1].limits)["max_labels"] = 1


def test_an_empty_engine_list_is_an_empty_immutable_result() -> None:
    assert decode_classifier_catalog(_document([])) == ()


def _changed(base: dict[str, object], **changes: object) -> dict[str, object]:
    return {**base, **changes}


_INVALID_ROWS: list[tuple[str, object]] = [
    ("non-object", "row"),
    ("missing-id", {"input_contracts": ["text"], "limits": None}),
    ("missing-contracts", {"id": "x", "limits": None}),
    ("missing-limits", {"id": "x", "input_contracts": ["text"]}),
    ("open-row", _row(extra=True)),
    ("empty-id", _row("")),
    ("integer-id", _row(7)),
    ("wrong-order", _row(contracts=["choice", "text"], limits=_CHOICE_LIMITS)),
    ("duplicate-contract", _row(contracts=["text", "text"])),
    ("nested-contract", _row(contracts=[["text"]])),
    ("unknown-contract", _row(contracts=["image"])),
    ("choice-null", _row(contracts=["choice"])),
    ("both-null", _row(contracts=["text", "choice"])),
    ("both-text-limits", _row(contracts=["text", "choice"], limits=_TEXT_LIMITS)),
    ("text-choice-limits", _row(limits=_CHOICE_LIMITS)),
    ("unknown-limit-contract", _row(limits=_changed(_TEXT_LIMITS, contract="v2"))),
    ("extra-limit", _row(limits=_changed(_TEXT_LIMITS, extra=1))),
    (
        "missing-limit",
        _row(limits={key: value for key, value in _TEXT_LIMITS.items() if key != "max_labels"}),
    ),
    ("bool-limit", _row(limits=_changed(_TEXT_LIMITS, max_labels=True))),
    ("float-limit", _row(limits=_changed(_TEXT_LIMITS, max_labels=4.0))),
    ("string-limit", _row(limits=_changed(_TEXT_LIMITS, max_labels="4"))),
    ("zero-limit", _row(limits=_changed(_TEXT_LIMITS, max_labels=0))),
    ("over-limit", _row(limits=_changed(_TEXT_LIMITS, max_labels=_MAX + 1))),
    ("choice-labels", _row(contracts=["choice"], limits=_changed(_CHOICE_LIMITS, max_labels=33))),
    (
        "choice-label-bytes",
        _row(contracts=["choice"], limits=_changed(_CHOICE_LIMITS, max_label_bytes=65)),
    ),
    ("choice-options", _row(contracts=["choice"], limits=_changed(_CHOICE_LIMITS, max_options=33))),
    (
        "options-over-labels",
        _row(contracts=["choice"], limits=_changed(_CHOICE_LIMITS, max_labels=1, max_options=2)),
    ),
    (
        "choice-description",
        _row(contracts=["choice"], limits=_changed(_CHOICE_LIMITS, max_description_chars=1025)),
    ),
    (
        "choice-instructions",
        _row(contracts=["choice"], limits=_changed(_CHOICE_LIMITS, max_instructions_chars=4097)),
    ),
]


@pytest.mark.parametrize(("_name", "row"), _INVALID_ROWS, ids=[row[0] for row in _INVALID_ROWS])
def test_an_unusable_row_is_omitted_without_disturbing_valid_order(_name: str, row: object) -> None:
    decoded = decode_classifier_catalog(_document([_row("before"), row, _row("after")]))

    assert [entry.id for entry in decoded] == ["before", "after"]


@pytest.mark.parametrize(
    "rows",
    [
        [_row("same"), _row("same")],
        [_row("same"), _row("same", contracts=["choice"], limits=None)],
    ],
    ids=["two-valid", "valid-and-unusable"],
)
def test_every_copy_of_a_duplicate_string_id_is_omitted(rows: list[object]) -> None:
    decoded = decode_classifier_catalog(_document([_row("before"), *rows, _row("after")]))

    assert [entry.id for entry in decoded] == ["before", "after"]


_BAD_DOCUMENTS: dict[str, bytes] = {
    "not-json": b"not json",
    "bad-utf8": b'{"object":"\xff"}',
    "repeated-envelope": b'{"object":"list","object":"list","data":[]}',
    "repeated-row": (
        b'{"object":"list","data":[{"id":"x","id":"x","input_contracts":["text"],"limits":null}]}'
    ),
    "nan": b'{"object":"list","data":[NaN]}',
    "infinity": b'{"object":"list","data":[Infinity]}',
    "negative-infinity": b'{"object":"list","data":[-Infinity]}',
    "overflow": (
        b'{"object":"list","data":[{"id":"x","input_contracts":["text"],'
        b'"limits":{"contract":"classifier-limits-v1","max_labels":1e999,'
        b'"max_label_bytes":1,"max_text_chars":1}}]}'
    ),
    "too-deep": b"[" * 100_000 + b"]" * 100_000,
    "top-level-list": b"[]",
    "open-envelope": b'{"object":"list","data":[],"extra":1}',
    "missing-envelope-key": b'{"object":"list"}',
    "wrong-object": b'{"object":"classifiers","data":[]}',
    "data-object": b'{"object":"list","data":{}}',
}


@pytest.mark.parametrize("body", list(_BAD_DOCUMENTS.values()), ids=list(_BAD_DOCUMENTS))
def test_a_malformed_document_is_one_permanent_contract_error(body: bytes) -> None:
    with pytest.raises(PlanningError) as caught:
        decode_classifier_catalog(body)

    assert caught.value.code == "engine_contract_error"
    assert caught.value.permanent is True
    assert caught.value.details == {"path": _PATH}


def _only_error(answer: _Answer, *, asynchronous: bool) -> sf.ScreamingFaceError:
    try:
        _reads([answer], asynchronous=asynchronous)
    except sf.ScreamingFaceError as exc:
        return exc
    raise AssertionError("the classifier read unexpectedly succeeded")


@_TWINS
@pytest.mark.parametrize("status", [401, 403])
def test_authentication_errors_keep_the_existing_category(asynchronous: bool, status: int) -> None:
    error = _only_error(httpx.Response(status), asynchronous=asynchronous)

    assert isinstance(error, AuthenticationError)
    assert (error.code, error.status, error.permanent) == ("authentication_required", status, True)


@_TWINS
@pytest.mark.parametrize(
    ("status", "permanent"),
    [(400, True), (404, True), (500, False), (502, False), (503, False), (504, False)],
)
def test_other_http_errors_use_the_existing_planning_contract_error(
    asynchronous: bool, status: int, permanent: bool
) -> None:
    error = _only_error(httpx.Response(status), asynchronous=asynchronous)

    assert isinstance(error, PlanningError)
    assert (error.code, error.status, error.permanent) == (
        "engine_contract_error",
        status,
        permanent,
    )


@_TWINS
def test_transport_errors_keep_the_existing_engine_unavailable_category(asynchronous: bool) -> None:
    error = _only_error(_UNREACHABLE, asynchronous=asynchronous)

    assert isinstance(error, EngineUnavailableError)
    assert isinstance(error.__cause__, httpx.ConnectError)


@_TWINS
def test_a_closed_real_client_keeps_its_runtime_error(asynchronous: bool) -> None:
    async def async_read() -> None:
        transport = httpx.MockTransport(lambda request: httpx.Response(200, request=request))
        client = sf.AsyncClient(engine_url=_BASE, http_transport=transport)
        reader = AsyncClassifierCatalog(client._http_get, client._engine_url)
        await client.aclose()
        await reader.read()

    if asynchronous:
        with pytest.raises(RuntimeError):
            asyncio.run(async_read())
        return
    transport = httpx.MockTransport(lambda request: httpx.Response(200, request=request))
    client = sf.Client(engine_url=_BASE, http_transport=transport)
    reader = ClassifierCatalog(client._http_get, client._engine_url)
    client.close()
    with pytest.raises(RuntimeError):
        reader.read()


def test_the_private_reader_imports_without_heavy_optional_dependencies() -> None:
    probe = (
        "import sys, screamingface._engine.classifiers\n"
        "print(sorted({m.partition('.')[0] for m in sys.modules} & {*sys.argv[1:]}))"
    )

    loaded = subprocess.run(
        [sys.executable, "-I", "-c", probe, "pydantic", "tortoise", "litellm"],
        check=True,
        capture_output=True,
        text=True,
    )

    assert loaded.stdout.strip() == "[]"


def _encoded_catalog(encoding: str) -> bytes:
    text = json.dumps(
        {"object": "list", "data": [_row()]},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return text.encode(encoding)


_NON_UTF8 = {
    "malformed-surrogate": _document([_row()]).replace(b'"classifier-a"', b'"\xed\xa0\x80"'),
    "utf-16": _encoded_catalog("utf-16"),
    "utf-32": _encoded_catalog("utf-32"),
}


@_TWINS
@pytest.mark.parametrize("body", list(_NON_UTF8.values()), ids=list(_NON_UTF8))
def test_a_non_utf8_success_is_a_permanent_contract_error(asynchronous: bool, body: bytes) -> None:
    error = _only_error(httpx.Response(200, content=body), asynchronous=asynchronous)

    assert isinstance(error, PlanningError)
    assert (error.code, error.status, error.permanent) == (
        "engine_contract_error",
        None,
        True,
    )
    assert error.details == {"path": _PATH}


@_TWINS
def test_valid_multibyte_utf8_stays_accepted(asynchronous: bool) -> None:
    id_ = "分類器-😀"
    body = json.dumps(
        {"object": "list", "data": [_row(id_)]},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")

    reads, _ = _reads([httpx.Response(200, content=body)], asynchronous=asynchronous)

    assert reads == [(ClassifierInfo(id_, ("text",), None),)]

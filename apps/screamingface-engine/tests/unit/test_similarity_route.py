"""The similarity route: one embedding call gives the similarity matrix of a step's voters.

FEATURE: OME-2183 unit 3, route `/ensemble/similarity/v1` (PRD similarity-call section 2.1 and the
TDD table of section 7: SC-1, SC-8, SC-11, SC-15, SC-16, SC-19, SC-20, SC-26, and the route part
of SC-21, SC-30 and SC-33). The cost, the budget and the operator contract are in
`test_similarity_route_contract.py`.
STORY: as a Candidate with a similarity vote, I get one SIMILARITY_RESULT text for the voters of the
step, or one declared failure code.
INVARIANT: no network. The route reaches the server only through a fake of the EmbeddingClient
port, and its aigateway client refuses each request.
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest
from combine_similarity_support import SIMILARITY_MODEL, similarity_intent, step
from combine_support import context_text
from similarity_stub_server import (
    BINDING,
    OUTPUTS,
    TEST_KEY,
    ScriptedEmbeddingClient,
    call_route,
    failed_call,
    similarity_endpoint,
    stub_vector,
)

from screamingface_engine.combine.similarity import parse_similarity_result, text_digest
from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.request_scope import RequestScope
from screamingface_engine.world.embedding_client import (
    EMBEDDING_REFUSED,
    EMBEDDING_TOO_MANY_INPUTS,
    EMBEDDING_UNAVAILABLE,
    EmbeddingCallError,
)
from screamingface_engine.world.similarity import SIMILARITY_UNSUPPORTED

_LOGGER = "screamingface_engine.world.similarity"
_MODULE = Path(__file__).resolve().parents[2] / "src/screamingface_engine/world/similarity.py"


def _route_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == _LOGGER]


# --- SC-1, SC-15: a failed call fails the step, with one error line ------------------------------


@pytest.mark.parametrize(
    ("code", "permanent", "status"),
    [
        pytest.param(EMBEDDING_UNAVAILABLE, False, 503, id="down"),
        pytest.param(EMBEDDING_REFUSED, True, 401, id="refused"),
    ],
)
@pytest.mark.asyncio
async def test_a_failed_call_fails_the_step_and_logs_one_error_line(
    code: str, permanent: bool, status: int, caplog: pytest.LogCaptureFixture
) -> None:
    """SC-S4, SC-S15: the code of the client, its permanence (the url4 retry rule reads it), one
    error line with the code and the status and no key; no fallback matrix (ans:Q10)."""
    failure = EmbeddingCallError("the call failed", code=code, permanent=permanent, status=status)
    caplog.set_level(logging.DEBUG, logger=_LOGGER)

    error, calls = await failed_call(similarity_endpoint(ScriptedEmbeddingClient(failure)), OUTPUTS)

    assert (error.code, error.permanent) == (code, permanent)
    assert calls == []
    [record] = _route_records(caplog)
    assert record.levelno == logging.ERROR
    assert f"code={code}" in record.getMessage()
    assert f"status={status}" in record.getMessage()
    assert TEST_KEY not in caplog.text


# --- SC-8, SC-11: the matrix ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_three_different_texts_make_one_call_and_a_symmetric_matrix() -> None:
    """SC-S1: one request with the three texts in order; the result names the step model."""
    client = ScriptedEmbeddingClient()

    result, _ = await call_route(similarity_endpoint(client), OUTPUTS)

    assert client.calls == [(SIMILARITY_MODEL, OUTPUTS, None)]
    parsed = parse_similarity_result(result)
    assert parsed.members == ("member_1", "member_2", "member_3")
    assert parsed.digests == tuple(text_digest(output) for output in OUTPUTS)
    assert parsed.model == SIMILARITY_MODEL
    assert parsed.dimensions == 8
    for row in range(3):
        assert parsed.matrix[row][row] == 1.0
        for column in range(3):
            assert parsed.matrix[row][column] == parsed.matrix[column][row]
            assert -1.0 <= parsed.matrix[row][column] <= 1.0


@pytest.mark.asyncio
async def test_a_repeated_text_is_sent_one_time_and_shares_one_row() -> None:
    """SC-S1, SC-S5: the distinct texts in first-appearance order."""
    client = ScriptedEmbeddingClient()

    result, _ = await call_route(similarity_endpoint(client), ("Paris", "Lyon", "Paris"))

    assert [texts for _, texts, _ in client.calls] == [("Paris", "Lyon")]
    matrix = parse_similarity_result(result).matrix
    assert matrix[0] == matrix[2]


# --- SC-21, SC-30, SC-33: no usable server -------------------------------------------------------


@pytest.mark.asyncio
async def test_an_endpoint_with_no_client_refuses_each_call(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SC-S13, SC-S23, SC-S26: similarity_unsupported, permanent, before any call (P3).

    The installer gives no client when the setting is not enabled; the settings that cause it (no
    base URL, a refused price, a key over plain http) are tested through the installer in
    `test_similarity_world.py` (test_sc21..., test_sc30..., test_sc33...).
    """
    caplog.set_level(logging.DEBUG, logger=_LOGGER)

    error, calls = await failed_call(similarity_endpoint(None), OUTPUTS)

    assert (error.code, error.permanent) == (SIMILARITY_UNSUPPORTED, True)
    assert calls == []
    assert _route_records(caplog) == []
    assert TEST_KEY not in str(error)


# --- SC-15: the cap and a refused request --------------------------------------------------------


@pytest.mark.asyncio
async def test_seventeen_distinct_texts_fail_before_a_call(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SC-S12: more than 16 distinct texts is embedding_too_many_inputs, with no request."""
    client = ScriptedEmbeddingClient()
    outputs = [f"answer {index}" for index in range(17)]
    caplog.set_level(logging.INFO, logger=_LOGGER)

    error, calls = await failed_call(similarity_endpoint(client), outputs)

    assert (error.code, error.permanent) == (EMBEDDING_TOO_MANY_INPUTS, True)
    assert client.calls == []
    assert calls == []
    [record] = _route_records(caplog)
    assert "code=embedding_too_many_inputs" in record.getMessage()


@pytest.mark.asyncio
async def test_sixteen_distinct_texts_make_one_call() -> None:
    client = ScriptedEmbeddingClient()
    outputs = [f"answer {index}" for index in range(16)]

    await call_route(similarity_endpoint(client), outputs)

    assert [len(texts) for _, texts, _ in client.calls] == [16]


# --- SC-16: the deadline -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_client_gets_the_deadline_of_the_run() -> None:
    """SC-S16: the adapter bounds each attempt by the time that remains for the Run."""
    client = ScriptedEmbeddingClient()

    await call_route(
        similarity_endpoint(client), OUTPUTS, scope=RequestScope(origin="run", deadline=123.0)
    )

    assert [deadline for _, _, deadline in client.calls] == [123.0]


@pytest.mark.no_default_scope
@pytest.mark.asyncio
async def test_a_call_with_no_request_scope_has_no_deadline() -> None:
    client = ScriptedEmbeddingClient()
    endpoint = similarity_endpoint(client)

    with capture_operation_calls():
        await endpoint(context_text(list(OUTPUTS)), similarity_intent(3), BINDING)

    assert [deadline for _, _, deadline in client.calls] == [None]


# --- SC-19, SC-20: the same bytes, and no text in a log line -------------------------------------


@pytest.mark.asyncio
async def test_the_same_call_two_times_gives_the_same_bytes() -> None:
    endpoint = similarity_endpoint(ScriptedEmbeddingClient())

    first, _ = await call_route(endpoint, OUTPUTS)
    second, _ = await call_route(endpoint, OUTPUTS)

    assert first == second


@pytest.mark.asyncio
async def test_the_one_log_line_has_counts_and_no_text_and_no_vector(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SC-S20: model, voters, distinct texts, characters and duration; the result has digests."""
    caplog.set_level(logging.DEBUG)

    result, _ = await call_route(similarity_endpoint(ScriptedEmbeddingClient()), OUTPUTS)

    [record] = _route_records(caplog)
    message = record.getMessage()
    assert record.levelno == logging.INFO
    for part in ("model=google/gemini-embedding-001", "voters=3", "texts=3", "chars=20"):
        assert part in message
    assert "source=live" in message
    for output in ("Paris", "Lyon"):
        assert output not in caplog.text
        assert output not in result
    for output in OUTPUTS:
        for number in stub_vector(output):
            assert repr(number) not in caplog.text


# --- SC-26: the embedded text is the normalized text ---------------------------------------------


@pytest.mark.asyncio
async def test_the_embedded_text_is_the_whole_reply_after_the_normalize_step() -> None:
    """SC-S3: extract whole@1, then normalize text@1."""
    client = ScriptedEmbeddingClient()
    intent = similarity_intent(2, normalize=step("text@1"))

    await call_route(similarity_endpoint(client), ("  Paris   Is Nice. ", "Lyon"), intent=intent)

    assert [texts for _, texts, _ in client.calls] == [("paris is nice", "lyon")]


# --- the envelope --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({}, id="no-binding"),
        pytest.param({"binding": "synthesis_1"}, id="other-binding"),
        pytest.param({"binding": "similarity_x"}, id="no-number"),
        pytest.param({"binding": "similarity_1", "seed": "1"}, id="extra-param"),
    ],
)
@pytest.mark.asyncio
async def test_a_wrong_binding_is_a_spec_error(params: dict[str, str]) -> None:
    client = ScriptedEmbeddingClient()

    error, _ = await failed_call(similarity_endpoint(client), OUTPUTS, params=params)

    assert (error.code, error.permanent) == ("combine_spec_invalid", True)
    assert client.calls == []


@pytest.mark.parametrize(
    ("intent", "code"),
    [
        pytest.param("not json", "combine_spec_invalid", id="not-json"),
        pytest.param(
            similarity_intent(3, extract=step("nope@1")), "combine_operator_unknown", id="unknown"
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_wrong_spec_fails_with_its_combine_code(intent: str, code: str) -> None:
    client = ScriptedEmbeddingClient()

    error, _ = await failed_call(similarity_endpoint(client), OUTPUTS, intent=intent)

    assert (error.code, error.permanent) == (code, True)
    assert client.calls == []


# --- C10: the route reaches the server only through the port -------------------------------------


def _imports(tree: ast.AST) -> list[tuple[ast.Import | ast.ImportFrom, bool]]:
    """Each import of the module, and whether it is under `if TYPE_CHECKING:`."""
    guarded: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
            guarded.update(id(child) for item in node.body for child in ast.walk(item))
    return [
        (node, id(node) in guarded)
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
    ]


def _names(node: ast.Import | ast.ImportFrom) -> set[str]:
    module = node.module if isinstance(node, ast.ImportFrom) else None
    found = {alias.name for alias in node.names}
    return found if module is None else found | {module}


def test_the_route_imports_no_adapter_no_url4_and_httpx_only_for_types() -> None:
    tree = ast.parse(_MODULE.read_text(encoding="utf-8"))

    for node, typing_only in _imports(tree):
        names = _names(node)
        assert "OpenAIEmbeddingClient" not in names
        assert not any(name == "url4" or name.startswith("url4.") for name in names)
        assert not any(name.endswith("router_vote") for name in names)
        if "httpx" in names:
            assert typing_only, "httpx is imported only under TYPE_CHECKING"

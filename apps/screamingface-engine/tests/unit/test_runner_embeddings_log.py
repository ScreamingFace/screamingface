"""The run's embeddings state line: a separate line from the pinned world line (OME-2183, C6).

FEATURE: each run states whether the similarity vote's embedding server is enabled, and whether its
key and price are set. A refused setting gets one ERROR line that names the env name, never its
value. The line never carries the URL, the key or the price value (SECRET RULE).
"""

from __future__ import annotations

import logging
import tomllib

import httpx
import pytest

from screamingface_engine import job_env
from screamingface_engine.runner.main import build_executor
from screamingface_engine.world.config import WorldConfig, parse_config
from screamingface_engine.world.models.registry import EMPTY_MODEL_WORLD

pytestmark = pytest.mark.asyncio

_RUN_LOGGER = "screamingface_engine.runner.main"
_AIGATEWAY = """
[aigateway]
default_route = "/m"
models = ["m"]
"""
_KEY = "sk-embed-secret-123"
_URL = "https://embed.example.test"


def _config() -> WorldConfig:
    return parse_config(tomllib.loads(_AIGATEWAY), {}, registry=EMPTY_MODEL_WORLD)


def _records(caplog: pytest.LogCaptureFixture, prefix: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage().startswith(prefix)]


async def _run(env: dict[str, str]) -> None:
    async with httpx.AsyncClient() as client:
        executor = build_executor(env, _config(), client=client)
        async for _ in executor.execute("'hello'"):
            pass


async def test_a_run_without_an_embedding_server_states_it_is_disabled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=_RUN_LOGGER):
        await _run({job_env.TOPIC: "t-e0"})

    (record,) = _records(caplog, "runner embeddings")
    assert record.name == _RUN_LOGGER
    assert record.levelno == logging.INFO
    assert record.getMessage() == "runner embeddings state=disabled key=unset price=unset"
    assert [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR and r.getMessage().startswith("runner embeddings")
    ] == []


async def test_a_configured_embedding_server_states_enabled_without_its_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {
        job_env.TOPIC: "t-e1",
        job_env.EMBEDDINGS_BASE_URL: _URL,
        job_env.EMBEDDINGS_API_KEY: _KEY,
        job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS: "0.02",
    }
    with caplog.at_level(logging.INFO, logger=_RUN_LOGGER):
        await _run(env)

    (record,) = _records(caplog, "runner embeddings")
    assert record.getMessage() == "runner embeddings state=enabled key=set price=set"
    assert _KEY not in caplog.text
    assert "embed.example.test" not in caplog.text
    assert "0.02" not in caplog.text


async def test_a_refused_plain_http_url_with_a_key_states_refused_and_logs_one_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {
        job_env.TOPIC: "t-e2",
        job_env.EMBEDDINGS_BASE_URL: "http://embed.example.test",
        job_env.EMBEDDINGS_API_KEY: _KEY,
    }
    with caplog.at_level(logging.INFO, logger=_RUN_LOGGER):
        await _run(env)

    (state,) = _records(caplog, "runner embeddings state=")
    assert state.levelno == logging.INFO
    assert state.getMessage() == "runner embeddings state=refused key=set price=unset"
    (error,) = [r for r in caplog.records if r.getMessage().startswith("runner embeddings refused")]
    assert error.levelno == logging.ERROR
    assert error.getMessage() == "runner embeddings refused setting=EMBEDDINGS_BASE_URL"
    assert _KEY not in caplog.text


async def test_a_negative_price_states_refused_and_names_the_price_setting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    env = {
        job_env.TOPIC: "t-e3",
        job_env.EMBEDDINGS_BASE_URL: _URL,
        job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS: "-1",
    }
    with caplog.at_level(logging.INFO, logger=_RUN_LOGGER):
        await _run(env)

    (error,) = [r for r in caplog.records if r.getMessage().startswith("runner embeddings refused")]
    assert error.levelno == logging.ERROR
    assert error.getMessage() == (
        "runner embeddings refused setting=EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS"
    )


async def test_the_pinned_world_line_is_unchanged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=_RUN_LOGGER):
        await _run({job_env.TOPIC: "t-e4"})

    (record,) = _records(caplog, "runner world topic=")
    assert record.getMessage() == (
        "runner world topic=t-e4 models=1 default_model=m web_tools=disabled "
        "cache=not-stated outbound=allowed"
    )

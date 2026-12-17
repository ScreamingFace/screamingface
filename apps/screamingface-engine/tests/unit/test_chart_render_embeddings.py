"""The similarity vote's embedding server reaches the runner pool, and never the App (OME-2183).

WHY render rather than read the template text: see `test_chart_render_run_email_key.py`.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

_CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm"
_RELEASE = "url4-cloud"
_NATS = "config.natsUrl=nats://nats.example:4222"
_BASE_URL = "https://openrouter.ai/api"
_PRICE = "0.02"
_KEY = "embed-key-xyz"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


def _render(*args: str) -> list[dict[str, Any]]:
    """`args` are raw helm arguments: a boolean takes `--set`, a price takes `--set-string`."""
    command = ["helm", "template", _RELEASE, str(_CHART), "--set-string", _NATS, *args]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _deployment(docs: list[dict[str, Any]], component: str) -> dict[str, Any]:
    for doc in docs:
        if doc["kind"] != "Deployment":
            continue
        if (component == "runner") == doc["metadata"]["name"].endswith("-runner"):
            return doc
    raise AssertionError(f"no {component} Deployment rendered")


def _secret_refs(deployment: dict[str, Any]) -> list[str]:
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    return [
        entry["secretRef"]["name"] for entry in container.get("envFrom", []) if "secretRef" in entry
    ]


def _configmaps(docs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {doc["metadata"]["name"]: doc for doc in docs if doc["kind"] == "ConfigMap"}


def _secrets(docs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {doc["metadata"]["name"]: doc for doc in docs if doc["kind"] == "Secret"}


def _runner_env(docs: list[dict[str, Any]]) -> dict[str, Any]:
    return next(cm for name, cm in _configmaps(docs).items() if name.endswith("-runner-env"))


def test_with_defaults_no_embeddings_name_or_secret_is_rendered() -> None:
    docs = _render()

    for config_map in _configmaps(docs).values():
        assert not any(key.startswith("EMBEDDINGS_") for key in config_map.get("data", {}))
    assert not any(name.endswith("-embeddings") for name in _secrets(docs))
    assert not any(
        name.endswith("-embeddings") for name in _secret_refs(_deployment(docs, "runner"))
    )


def test_the_url_and_the_price_reach_the_runner_env_and_the_app_gets_none() -> None:
    docs = _render(
        "--set",
        f"config.embeddingsBaseUrl={_BASE_URL}",
        "--set-string",
        f"config.embeddingsPriceUsdPerMillionTokens={_PRICE}",
    )

    data = _runner_env(docs)["data"]
    assert data["EMBEDDINGS_BASE_URL"] == _BASE_URL
    assert data["EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS"] == _PRICE
    for name, config_map in _configmaps(docs).items():
        assert "EMBEDDINGS_API_KEY" not in config_map.get("data", {}), name
        if not name.endswith("-runner-env"):
            assert not any(key.startswith("EMBEDDINGS_") for key in config_map.get("data", {})), (
                name
            )


def test_the_key_travels_by_secret_and_never_by_configmap() -> None:
    """INVARIANT: the embeddings key is in a Secret attached by envFrom, never in a ConfigMap."""
    docs = _render("--set", "embeddings.enabled=true", "--set", f"embeddings.apiKey={_KEY}")

    secret_name = next(name for name in _secrets(docs) if name.endswith("-embeddings"))
    assert _secrets(docs)[secret_name]["stringData"]["EMBEDDINGS_API_KEY"] == _KEY
    assert secret_name in _secret_refs(_deployment(docs, "runner"))
    assert _KEY not in yaml.safe_dump(list(_configmaps(docs).values()))


def test_an_operators_own_secret_is_referenced_and_none_is_created() -> None:
    docs = _render(
        "--set", "embeddings.enabled=true", "--set", "embeddings.existingSecret=my-embeddings"
    )

    assert not any(name.endswith("-embeddings") for name in _secrets(docs))
    assert "my-embeddings" in _secret_refs(_deployment(docs, "runner"))


def test_enabled_without_a_key_source_fails_the_render() -> None:
    with pytest.raises(subprocess.CalledProcessError) as failure:
        _render("--set", "embeddings.enabled=true")

    assert "/embeddings/" in failure.value.stderr


def test_an_unknown_embeddings_key_fails_the_render() -> None:
    with pytest.raises(subprocess.CalledProcessError):
        _render("--set", "embeddings.bogus=x")

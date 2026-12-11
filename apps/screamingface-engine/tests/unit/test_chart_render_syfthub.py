"""The SyftHub route settings reach the runner pool only, and only when they are set.

SyftHub route, plan U3, PD18, CH-1, CH-2.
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
_HUB_KEY = "URL4_CLOUD_SYFTHUB_URL"
_SPACE_KEY = "URL4_CLOUD_SYFTHUB_SPACE_URL"
_HUB = "https://hub.example.org"
_SPACE = "https://alice.space.example.org"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


def _run(*sets: str) -> subprocess.CompletedProcess[str]:
    args = [
        "helm",
        "template",
        _RELEASE,
        str(_CHART),
        "--set-string",
        "config.natsUrl=nats://nats.example:4222",
    ]
    for value in sets:
        args += ["--set-string", value]
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _render(*sets: str) -> list[dict[str, Any]]:
    result = _run(*sets)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _runner_env(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """The data of the runner pool's environment ConfigMap."""
    found = [
        doc["data"]
        for doc in docs
        if doc.get("kind") == "ConfigMap" and doc["metadata"]["name"].endswith("-runner-env")
    ]
    assert len(found) == 1, found
    return found[0]


def _other_configmaps(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The data of every ConfigMap that is not the runner pool's environment."""
    return [
        doc.get("data", {})
        for doc in docs
        if doc.get("kind") == "ConfigMap" and not doc["metadata"]["name"].endswith("-runner-env")
    ]


def test_the_runner_env_has_both_settings_when_they_are_set() -> None:
    """CH-1: both values reach the runner environment ConfigMap."""
    data = _runner_env(_render(f"config.syfthubUrl={_HUB}", f"config.syfthubSpaceUrl={_SPACE}"))

    assert data[_HUB_KEY] == _HUB
    assert data[_SPACE_KEY] == _SPACE


def test_the_runner_env_has_neither_key_by_default() -> None:
    """CH-2: an unset chart renders neither key."""
    data = _runner_env(_render())

    assert _HUB_KEY not in data
    assert _SPACE_KEY not in data


def test_the_two_values_change_nothing_else_in_the_runner_env() -> None:
    """CH-2: setting the values adds exactly the two keys and no other change."""
    default = _runner_env(_render())
    set_both = _runner_env(_render(f"config.syfthubUrl={_HUB}", f"config.syfthubSpaceUrl={_SPACE}"))

    without_keys = {k: v for k, v in set_both.items() if k not in (_HUB_KEY, _SPACE_KEY)}
    assert without_keys == default


def test_each_value_renders_alone() -> None:
    """CH-1: the Space origin renders by itself, with no Hub key."""
    data = _runner_env(_render(f"config.syfthubSpaceUrl={_SPACE}"))

    assert data[_SPACE_KEY] == _SPACE
    assert _HUB_KEY not in data


def test_no_other_configmap_names_the_syfthub_settings() -> None:
    """PD18: only the runner pool's environment carries the two settings."""
    docs = _render(f"config.syfthubUrl={_HUB}", f"config.syfthubSpaceUrl={_SPACE}")

    for data in _other_configmaps(docs):
        assert _HUB_KEY not in data
        assert _SPACE_KEY not in data

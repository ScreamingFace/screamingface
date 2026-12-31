"""The chart runs one App, and refuses to be told otherwise (E5 P1 spec).

FEATURE: first-class Runs. INVARIANT: one live App process writes Candidate outcomes, which is what
keeps a topic's outcomes in order. Two Apps overlap only while a rollout replaces one.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def _template(*values: str) -> subprocess.CompletedProcess[str]:
    args = ["helm", "template", "engine", str(_CHART)]
    args += ["--set-string", "config.natsUrl=nats://nats.example:4222"]
    for value in values:
        args += ["--set", value]
    return subprocess.run(args, capture_output=True, text=True, check=False)


def test_one_app_renders() -> None:
    rendered = _template("replicaCount=1")

    assert rendered.returncode == 0, rendered.stderr
    apps = [
        doc
        for doc in yaml.safe_load_all(rendered.stdout)
        if doc
        and doc["kind"] == "Deployment"
        and not doc["metadata"]["name"].endswith(("-runner", "-garage"))
    ]
    assert [doc["spec"]["replicas"] for doc in apps] == [1]


@pytest.mark.parametrize("count", [0, 2])
def test_any_other_count_is_refused_before_anything_is_applied(count: int) -> None:
    refused = _template(f"replicaCount={count}")

    assert refused.returncode != 0
    assert "replicaCount" in refused.stderr

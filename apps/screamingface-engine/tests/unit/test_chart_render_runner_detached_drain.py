"""A detached Run's Candidate can run 7 days (OME-2085 C12). With runner autoscaling on, the chart
refuses a drain shorter than that: a scale-down may remove a busy pod. The chart restates the
Engine's longest detached deadline; a test keeps the two in step.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

_APP_ROOT = Path(__file__).resolve().parents[2]
_CHART = _APP_ROOT / "deploy" / "helm"
# What the chart adds to the longest detached Run for the time after the Run's deadline.
_MARGIN_S = 300.0
_RELEASE = "url4-cloud"
_NAMESPACE = "sf-test"
_ENABLED = {
    "runnerPool.autoscaling.enabled": "true",
    "runnerPool.autoscaling.minReplicas": "2",
    "runnerPool.autoscaling.maxReplicas": "5",
    "runnerPool.maxAckPending": "4",
    "runnerPool.drainGraceS": "605100",
    "runnerPool.terminationGracePeriodSeconds": "605125",
}

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


def _helm(**overrides: str) -> subprocess.CompletedProcess[str]:
    args = [
        "helm",
        "template",
        _RELEASE,
        str(_CHART),
        "--namespace",
        _NAMESPACE,
        "--set-string",
        "config.natsUrl=nats://nats.example:4222",
    ]
    for key, value in overrides.items():
        args += ["--set", f"{key}={value}"]
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _render(**overrides: str) -> list[dict[str, Any]]:
    result = _helm(**overrides)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _refusal(**overrides: str) -> str:
    result = _helm(**overrides)
    assert result.returncode != 0, "the render must refuse these values"
    return result.stderr


def _of_kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in docs if doc.get("kind") == kind]


def test_a_drain_below_the_longest_detached_run_is_refused() -> None:
    stderr = _refusal(
        **{
            **_ENABLED,
            "runnerPool.drainGraceS": "605099",
            "runnerPool.terminationGracePeriodSeconds": "605124",
        }
    )

    assert "runnerPool.drainGraceS (605099)" in stderr
    assert "must be >= 605100" in stderr


def test_a_drain_of_the_longest_detached_run_is_accepted() -> None:
    docs = _render(**_ENABLED)

    assert _of_kind(docs, "ScaledObject")


def test_the_termination_grace_must_cover_the_long_drain() -> None:
    stderr = _refusal(**{**_ENABLED, "runnerPool.terminationGracePeriodSeconds": "605124"})

    assert "runnerPool.terminationGracePeriodSeconds (605124)" in stderr


def test_the_chart_restates_the_engines_longest_detached_run() -> None:
    """The chart cannot import Python, so the test reads the template's number (as
    `test_the_charts_kill_grace_literal_matches_the_workers_constant` does)."""
    from screamingface_engine import job_env
    from screamingface_engine.config import Settings
    from screamingface_engine.worker import supervisor

    settings = Settings()
    template = (_CHART / "templates" / "deployment-runner.yaml").read_text()
    match = re.search(r"\$longestDetachedRunS := ([\d.]+)", template)
    assert match, "the template must restate the longest detached run"
    assert float(match.group(1)) == settings.run_detached_deadline_max_s + _MARGIN_S
    # INVARIANT: the margin covers everything the worker adds after the Run's deadline: the
    # driver's backstop (spec C11), the stream grace and the hard-wall margin. If one of them
    # grows past the margin, the chart's number is too short and this test must fail.
    after_the_deadline = (
        settings.run_driver_lease_s
        + 4 * settings.run_driver_tick_s
        + job_env.DEFAULT_STREAM_GRACE_S
        + supervisor.DEADLINE_MARGIN_S
        + supervisor.KILL_GRACE_S
    )
    assert after_the_deadline <= _MARGIN_S

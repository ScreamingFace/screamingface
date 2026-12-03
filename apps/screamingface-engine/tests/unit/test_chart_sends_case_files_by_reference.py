"""The Engine chart sends Case files by blob reference unless a deployment turns it off (OME-1970).

FEATURE: Case files by blob reference (OME-1970). The chart renders ``config.aigatewayBlobRefs``
into the Runner's ``AIGATEWAY_BLOB_REFS`` (``templates/configmap-runner-env.yaml``), and that value
beats the image's own ``url4.toml``. INVARIANT: the chart's own defaults, alone and with this
repo's cloud overlay (``values-cloud.yaml``), render ``"true"``, so a Case over the inline cap
(12,320,768 bytes; EnigmaEval's Case 283 is 20,549,694) can run without a values edit.
AIDEV-NOTE: an environment's own values file lives outside this repo and can still set ``false``;
these renders prove only what this chart ships.

WHY render rather than read the template text: see `test_chart_render_tracing.py`.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_CHART: Path = Path(__file__).resolve().parents[2] / "deploy" / "helm"
_RELEASE = "url4-cloud"
_RUNNER_ENV = f"{_RELEASE}-{_RELEASE}-runner-env"
_NATS = "config.natsUrl=nats://nats.example:4222"
# WHY these three: the cloud overlay leaves them empty for each environment to fill, and the
# chart's schema refuses an empty one.
_CLOUD_REQUIRED = (
    "gateway.parentRef.name=gateway.example",
    "gateway.cloudflareAccess.audience=audience.example",
    "gateway.cloudflareAccess.teamDomain=team.example.cloudflareaccess.com",
)

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


def _blob_refs(*args: str) -> str:
    """The ``AIGATEWAY_BLOB_REFS`` the Runner's ConfigMap carries, rendered with ``args``."""

    command: list[str] = ["helm", "template", _RELEASE, str(_CHART), "--set-string", _NATS, *args]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    for doc in yaml.safe_load_all(result.stdout):
        if doc and doc.get("kind") == "ConfigMap" and doc["metadata"]["name"] == _RUNNER_ENV:
            return doc["data"]["AIGATEWAY_BLOB_REFS"]
    raise AssertionError(f"no ConfigMap/{_RUNNER_ENV} in the rendered chart")


def test_the_chart_renders_case_files_by_reference_by_default() -> None:
    assert _blob_refs() == "true"


def test_the_cloud_overlay_keeps_case_files_by_reference() -> None:
    cloud: list[str] = ["-f", str(_CHART / "values-cloud.yaml")]
    for setting in _CLOUD_REQUIRED:
        cloud += ["--set-string", setting]

    assert _blob_refs(*cloud) == "true"


def test_a_deployment_can_still_turn_case_files_by_reference_off() -> None:
    # STORY: as an operator rolling back, one values line sends the Runner inline again.
    assert _blob_refs("--set", "config.aigatewayBlobRefs=false") == "false"

"""The Engine chart sends Case files by blob reference unless a deployment turns it off (OME-1970).

FEATURE: Case files by blob reference (OME-1970). The chart renders ``config.aigatewayBlobRefs``
into the Runner's ``AIGATEWAY_BLOB_REFS`` (``templates/configmap-runner-env.yaml``), and that value
beats the image's own ``url4.toml``. INVARIANT: the chart's default is on, so every environment
Kargo deploys from this chart gets references with the code that serves them, and a Case over the
inline cap (12,320,768 bytes; EnigmaEval's Case 283 is 20,549,694) can run without a values edit.
"""

from __future__ import annotations

import re
from pathlib import Path

_CHART: Path = Path(__file__).resolve().parents[2] / "deploy" / "helm"


def _config_value(key: str) -> str:
    """The literal value of ``config.<key>`` in the chart's values.yaml (two-space indent)."""

    text: str = (_CHART / "values.yaml").read_text(encoding="utf-8")
    config: str = text.split("\nconfig:\n", 1)[1]
    match: re.Match[str] | None = re.search(rf"^  {key}: (\S+)", config, flags=re.MULTILINE)
    assert match is not None, f"config.{key} not found in values.yaml"
    return match.group(1)


def test_the_chart_sends_case_files_by_reference_by_default() -> None:
    assert _config_value("aigatewayBlobRefs") == "true"


def test_the_runner_reads_the_chart_value_so_the_default_reaches_it() -> None:
    template: str = (_CHART / "templates" / "configmap-runner-env.yaml").read_text(encoding="utf-8")

    assert "AIGATEWAY_BLOB_REFS: {{ .Values.config.aigatewayBlobRefs | quote }}" in template

"""A control-plane image tag that can roll out exists only after its benchmark image built.

FEATURE: dataset Sample id to Case id table (OME-1821, PR #2327 review 2).

WHY: the hosted control plane holds no prepared bundle, so its lookup answers from the committed
table and cannot run the bundle check. Case Preparation in the benchmark image build is what
catches a stale table. If the control-plane tag is published before that build finishes, a
deployment can select it after the build failed and serve the stale mapping.

INVARIANT: in the dev and release workflows the control-plane build pushes only a staging tag
(`build-…`); the benchmark image is built FROM that staging tag; the tags a deployment selects
(`main-<sha>`, the version, `latest`) are added by a `promote` job that needs the benchmark
build; and the release is cut only after the promotion.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO = Path(__file__).parents[4]
_CONTROL_PLANE = "screamingface-engine:"
_GHCR = "ghcr.io/screamingface/screamingface-engine"
_ACR = "acropenmined.azurecr.io/screamingface-engine"
_DEV = _REPO / ".github/workflows/dev-build-screamingface-engine.yml"
_RELEASE = _REPO / ".github/workflows/release-screamingface-engine.yml"


def _jobs(workflow: Path) -> dict[str, Any]:
    return yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]


def _needs(job: dict[str, Any]) -> set[str]:
    needs = job.get("needs", [])
    return {needs} if isinstance(needs, str) else set(needs)


def _build_step(job: dict[str, Any]) -> dict[str, Any]:
    (step,) = [s for s in job["steps"] if "build-push-action" in s.get("uses", "")]
    return step["with"]


def _tags(job: dict[str, Any]) -> list[str]:
    repo = job.get("env", {}).get("REPO", "")
    raw = _build_step(job)["tags"].replace("${{ env.REPO }}", repo)
    return [t.strip() for t in raw.split("\n") if t.strip()]


@pytest.mark.parametrize("workflow", [_DEV, _RELEASE], ids=["dev", "release"])
def test_the_control_plane_build_pushes_only_a_staging_tag(workflow: Path) -> None:
    tags = _tags(_jobs(workflow)["image"])

    assert tags
    assert all(t.rsplit(":", 1)[1].startswith("build-") for t in tags), tags


def test_the_dev_staging_tag_never_reaches_the_registry_the_cluster_pulls_from() -> None:
    # The staging tag goes to GHCR only: the registry host is compared whole.
    assert {t.split("/", 1)[0] for t in _tags(_jobs(_DEV)["image"])} == {"ghcr.io"}


@pytest.mark.parametrize("workflow", [_DEV, _RELEASE], ids=["dev", "release"])
def test_the_benchmark_image_is_built_from_the_staging_tag(workflow: Path) -> None:
    job = _jobs(workflow)["benchmark-image"]
    base = job.get("env", {}).get("BASE", "")
    (arg,) = [
        line.strip().replace("${{ env.BASE }}", base)
        for line in _build_step(job)["build-args"].split("\n")
        if line.strip().startswith("BASE=")
    ]

    assert "image" in _needs(job)
    assert arg.startswith(f"BASE={_GHCR}:build-"), arg


@pytest.mark.parametrize(
    ("workflow", "promoted"),
    [
        (
            _DEV,
            [
                _GHCR + ":main-${{ needs.image.outputs.short }}",
                _ACR + ":main-${{ needs.image.outputs.short }}",
                _ACR + ":main-${{ github.sha }}",
            ],
        ),
        (
            _RELEASE,
            [_GHCR + ":${{ needs.verify.outputs.version }}", _GHCR + ":latest"],
        ),
    ],
    ids=["dev", "release"],
)
def test_the_deployable_tags_are_added_only_after_the_benchmark_build(
    workflow: Path, promoted: list[str]
) -> None:
    jobs = _jobs(workflow)
    promote = jobs["promote"]
    script = "\n".join(step.get("run", "") for step in promote["steps"])

    assert {"image", "benchmark-image"} <= _needs(promote)
    assert "docker buildx imagetools create" in script
    for tag in promoted:
        assert tag in script, tag
    # No other job names a deployable control-plane tag as something it pushes.
    for name, job in jobs.items():
        if name in {"promote", "benchmark-image", "release"}:
            continue
        pushed = _tags(job) if name == "image" else []
        assert not any(_CONTROL_PLANE in t and ":build-" not in t for t in pushed), name


def test_the_release_is_cut_only_after_the_promotion() -> None:
    assert "promote" in _needs(_jobs(_RELEASE)["release"])

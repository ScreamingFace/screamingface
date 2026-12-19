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

import re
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


# --- PR #2327 review 3: the promoted image is the one the benchmark build checked -------------
#
# WHY: a staging tag can be moved. Two runs for one version (a tag push and a manual dispatch)
# push to the same `build-<version>` tag; if the benchmark build and the promotion each read the
# tag again, run A can promote run B's image, which no benchmark build of A ever checked.
#
# INVARIANT: the control-plane build publishes its image digest as a job output, and BOTH the
# benchmark image's base and the promotion source name the image by that digest. A re-run of a
# failed job reads the same job output, so a retry promotes the same image.

_DIGEST = "${{ needs.image.outputs.digest }}"


def _base_arg(job: dict[str, Any]) -> str:
    base = job.get("env", {}).get("BASE", "")
    (arg,) = [
        line.strip().replace("${{ env.BASE }}", base)
        for line in _build_step(job)["build-args"].split("\n")
        if line.strip().startswith("BASE=")
    ]
    return arg.removeprefix("BASE=")


def _promotion(job: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The (targets, sources) of the promote job's single `imagetools create` call."""
    (script,) = [s["run"] for s in job["steps"] if "imagetools create" in s.get("run", "")]
    # WHY not a plain split: a `${{ … }}` expression holds spaces and must stay one word.
    words = re.findall(r"(?:\$\{\{.*?\}\}|[^\s\\])+", script)
    args = words[words.index("create") + 1 :]
    targets = [args[i + 1] for i, word in enumerate(args) if word == "-t"]
    sources = [
        word for i, word in enumerate(args) if word != "-t" and (i == 0 or args[i - 1] != "-t")
    ]
    return targets, sources


@pytest.mark.parametrize("workflow", [_DEV, _RELEASE], ids=["dev", "release"])
def test_the_control_plane_build_publishes_its_digest(workflow: Path) -> None:
    job = _jobs(workflow)["image"]
    (step,) = [s for s in job["steps"] if "build-push-action" in s.get("uses", "")]

    assert step.get("id"), "the build step needs an id to expose its digest"
    assert job["outputs"]["digest"] == "${{ steps." + step["id"] + ".outputs.digest }}"


@pytest.mark.parametrize("workflow", [_DEV, _RELEASE], ids=["dev", "release"])
def test_the_benchmark_base_is_pinned_to_the_digest_this_run_built(workflow: Path) -> None:
    base = _base_arg(_jobs(workflow)["benchmark-image"])

    assert base.startswith(_GHCR + ":build-"), base
    assert base.endswith("@" + _DIGEST), base


@pytest.mark.parametrize("workflow", [_DEV, _RELEASE], ids=["dev", "release"])
def test_the_promotion_source_is_the_digest_the_benchmark_build_checked(workflow: Path) -> None:
    jobs = _jobs(workflow)
    targets, sources = _promotion(jobs["promote"])

    assert targets
    # One source, named by digest alone: a tag here could be moved by another run.
    assert sources == [f"{_GHCR}@{_DIGEST}"], sources
    # The same image the benchmark build was layered on.
    assert _base_arg(jobs["benchmark-image"]).rsplit("@", 1)[1] == sources[0].rsplit("@", 1)[1]


@pytest.mark.parametrize("workflow", [_DEV, _RELEASE], ids=["dev", "release"])
def test_no_job_after_the_build_reads_the_staging_tag_without_the_digest(workflow: Path) -> None:
    text = workflow.read_text(encoding="utf-8")
    image_job_end = text.index("\n  benchmark-image:")

    for line in text[image_job_end:].splitlines():
        if line.lstrip().startswith("#"):
            continue
        if f"{_CONTROL_PLANE}build-" in line.replace("${{ env.BASE }}", _GHCR):
            assert line.rstrip().endswith("@" + _DIGEST), line

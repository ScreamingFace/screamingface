"""The gateway image gives freed request bodies back to the OS (OME-2004, PR 2).

FEATURE: OME-2004, the production gateway pod OOM-killed again and again. PR 1 (#2136) freed each
model call's request body when the call ends; glibc's malloc still kept the freed 10-32 MB bodies
in its heap, because it raises its mmap threshold after the first big free (up to 32 MiB on
64-bit). The runtime stage of the image pins the threshold at 1 MiB, so every block over it is
returned to the OS on free.

INVARIANT under test: the stage prod runs (``runtime``) sets ``MALLOC_MMAP_THRESHOLD_=1048576``,
on a glibc base image, and nothing later in that stage removes it, so the pod's memory returns to
idle between calls instead of growing to its 512 Mi limit.
AIDEV-NOTE: this reads the Dockerfile text; this app's CI does not build the image, so these
checks stand in for a smoke test of the running process.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

DOCKERFILE: Path = Path(__file__).resolve().parents[2] / "Dockerfile"
# 1 MiB: large enough that ordinary small objects stay in the heap (no mmap per dict), small
# enough that every request body, picture or PDF is mmap'ed and returned on free.
THRESHOLD: str = "1048576"
VARIABLE: str = "MALLOC_MMAP_THRESHOLD_"


def _runtime_stage() -> str:
    """The text of the Dockerfile's ``runtime`` stage, from its image name on, lines joined."""
    text: str = DOCKERFILE.read_text(encoding="utf-8").replace("\\\n", " ")
    stages: list[str] = re.split(r"(?m)^FROM\s+", text)
    runtime: list[str] = [stage for stage in stages if re.match(r"\S+\s+AS\s+runtime\b", stage)]
    assert len(runtime) == 1, "the Dockerfile has exactly one runtime stage"
    return runtime[0]


def _instructions(stage: str) -> list[str]:
    """The stage's instruction lines, comments and blank lines dropped."""
    return [line for line in stage.splitlines() if line.strip() and not line.startswith("#")]


def _runtime_env() -> dict[str, str]:
    """Every ENV key=value of the Dockerfile's ``runtime`` stage."""
    env: dict[str, str] = {}
    for line in _instructions(_runtime_stage()):
        if line.startswith("ENV "):
            for pair in shlex.split(line[len("ENV ") :]):
                key, _, value = pair.partition("=")
                env[key] = value
    return env


def test_freed_request_bodies_go_back_to_the_os_in_the_image_prod_runs() -> None:
    # WHY: unset, glibc's dynamic threshold kept every freed 18 MB body in the heap; measured on
    # the full gateway the pod then climbed to its 512 Mi limit across waves of calls.
    assert _runtime_env().get(VARIABLE) == THRESHOLD


def test_the_runtime_image_uses_glibc_so_the_threshold_is_honoured() -> None:
    # WHY: only glibc reads MALLOC_MMAP_THRESHOLD_; musl (the alpine images) ignores it, so a
    # base-image swap to alpine would keep the ENV line and silently bring the OOM kills back.
    image: str = _runtime_stage().split()[0]
    assert "alpine" not in image.lower(), f"runtime image {image} is musl-based"


def test_nothing_in_the_runtime_stage_removes_the_threshold() -> None:
    # WHY: an entrypoint like `env -u MALLOC_MMAP_THRESHOLD_ aigateway` or a later ENV override
    # keeps the ENV line in place while the process runs without it; the ENV line must be the
    # variable's only mention among the stage's instructions.
    mentions: list[str] = [line for line in _instructions(_runtime_stage()) if VARIABLE in line]
    assert mentions == [f"ENV {VARIABLE}={THRESHOLD}"], mentions

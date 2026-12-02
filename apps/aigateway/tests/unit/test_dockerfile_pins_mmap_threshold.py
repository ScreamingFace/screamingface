"""The gateway Dockerfile pins glibc's mmap threshold in the stage the build ships (OME-2004, PR 2).

FEATURE: OME-2004, the production gateway pod OOM-killed again and again. PR 1 (#2136) freed each
model call's request body when the call ends; glibc's malloc still kept the freed 10-32 MB bodies
in its heap, because it raises its mmap threshold after the first big free (up to 32 MiB on
64-bit). The runtime stage of the image sets ``MALLOC_MMAP_THRESHOLD_``, which pins a static
1 MiB threshold: a large allocation that no free heap chunk can serve gets its own mapping (mmap)
and goes back to the kernel on free. Setting it also turns off glibc's dynamic adjustment of both
the mmap threshold and the trim threshold, process-wide.

INVARIANT under test (a Dockerfile config pin): the build ships the Dockerfile's final stage
(no ``--target``), so ``runtime`` must be that final stage; it must start from a named Debian
image (glibc, which reads the variable; musl ignores it); it must set
``MALLOC_MMAP_THRESHOLD_=1048576``; and nothing else in that stage may unset it, override it
through ``GLIBC_TUNABLES``, or start the process with a cleared environment (``env -i``).
AIDEV-NOTE: this reads the Dockerfile text only. This app's CI does not build the image, so no
check here runs the process; an override from outside the Dockerfile (a chart env, a build
``--target``) would pass these tests.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

DOCKERFILE: Path = Path(__file__).resolve().parents[2] / "Dockerfile"
# 1 MiB: large enough that ordinary small objects stay in the heap (no mmap per dict), small
# enough that a request body, picture or PDF that misses the heap's free list gets its own mapping
# and goes back to the kernel on free.
THRESHOLD: str = "1048576"
VARIABLE: str = "MALLOC_MMAP_THRESHOLD_"
# glibc.malloc.mmap_threshold or glibc.malloc.mmap_max=0 in this variable override the pin.
TUNABLES: str = "GLIBC_TUNABLES"
# Debian releases whose images ship glibc; a tag naming one of them (python:3.13-slim-bookworm,
# uv:python3.13-bookworm-slim) is the positive sign of a glibc base.
DEBIAN_GLIBC_RELEASES: frozenset[str] = frozenset({"bullseye", "bookworm", "trixie"})
RUNTIME_STAGE: re.Pattern[str] = re.compile(r"(?:--\S+\s+)*\S+\s+(?i:AS)\s+runtime\b")


def _stages() -> list[str]:
    """Every build stage of the Dockerfile, in order, each from its image name on, lines joined."""
    text: str = DOCKERFILE.read_text(encoding="utf-8").replace("\\\n", " ")
    # The first piece is the text before the first FROM (comments, global ARGs), not a stage.
    return re.split(r"(?mi)^FROM\s+", text)[1:]


def _runtime_stage() -> str:
    """The text of the Dockerfile's ``runtime`` stage."""
    runtime: list[str] = [stage for stage in _stages() if RUNTIME_STAGE.match(stage)]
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


def _runtime_base_image() -> str:
    """The image the ``runtime`` stage starts from, past any ``--platform=`` style flags."""
    words: list[str] = _runtime_stage().split()
    return next(word for word in words if not word.startswith("--"))


def _command_words(line: str) -> list[str]:
    """The words of an ENTRYPOINT or CMD line, from its exec (JSON) or shell form."""
    _, _, rest = line.partition(" ")
    rest = rest.strip()
    if rest.startswith("["):
        words: list[str] = [str(word) for word in json.loads(rest)]
        return words
    return shlex.split(rest)


def _clears_environment(words: list[str]) -> bool:
    """Whether the command runs ``env`` with ``-i`` / ``-`` / ``--ignore-environment``."""
    for index, word in enumerate(words):
        if Path(word).name != "env":
            continue
        for flag in words[index + 1 :]:
            if flag in ("-", "--ignore-environment") or re.fullmatch(r"-[A-Za-z]*i[A-Za-z]*", flag):
                return True
    return False


def test_the_runtime_stage_is_the_final_stage_the_build_ships() -> None:
    # WHY: the release and dev build workflows build this Dockerfile with no --target, so they ship
    # its LAST stage; a stage added after runtime would ship without the pin.
    last: str = _stages()[-1]
    first_line: str = last.splitlines()[0]
    assert RUNTIME_STAGE.match(last), f"the final stage is not runtime: FROM {first_line}"


def test_the_runtime_stage_pins_a_static_1_mib_mmap_threshold() -> None:
    # WHY: unset, glibc's dynamic threshold kept every freed 18 MB body in the heap; measured on
    # the full gateway the pod was OOM-killed at its 512 Mi limit in the second wave of calls.
    assert _runtime_env().get(VARIABLE) == THRESHOLD


def test_the_runtime_base_image_is_a_named_debian_glibc_image() -> None:
    # WHY: only glibc reads MALLOC_MMAP_THRESHOLD_; musl (alpine and other musl images) ignores it,
    # so a base-image swap would keep the ENV line and silently bring the OOM kills back. An
    # ARG-substituted base (FROM ${BASE}) can't be checked from the text, so it is refused too.
    image: str = _runtime_base_image()
    assert "$" not in image, f"runtime image {image} is ARG-substituted, so its libc is unknown"
    name_and_tag: str = image.split("@", 1)[0].rsplit("/", 1)[-1]
    tag: str = name_and_tag.partition(":")[2]
    releases: set[str] = set(re.split(r"[-.]", tag)) & DEBIAN_GLIBC_RELEASES
    assert releases, f"runtime image {image} does not name a Debian glibc release in its tag"


def test_nothing_in_the_runtime_stage_removes_the_threshold() -> None:
    # WHY: an entrypoint like `env -u MALLOC_MMAP_THRESHOLD_ aigateway` or a later ENV override
    # keeps the ENV line in place while the process runs without it; the ENV line must be the
    # variable's only mention among the stage's instructions.
    mentions: list[str] = [line for line in _instructions(_runtime_stage()) if VARIABLE in line]
    assert mentions == [f"ENV {VARIABLE}={THRESHOLD}"], mentions


def test_nothing_in_the_runtime_stage_overrides_malloc_tunables_or_clears_the_environment() -> None:
    # WHY: on glibc 2.36 a GLIBC_TUNABLES of glibc.malloc.mmap_threshold (higher) or
    # glibc.malloc.mmap_max=0 overrides the pin without mentioning MALLOC_MMAP_THRESHOLD_, and an
    # `env -i aigateway` entrypoint starts the process with no environment at all.
    instructions: list[str] = _instructions(_runtime_stage())
    tunables: list[str] = [line for line in instructions if TUNABLES in line]
    assert tunables == [], tunables
    launches: list[str] = [
        line for line in instructions if line.split(" ", 1)[0].upper() in ("ENTRYPOINT", "CMD")
    ]
    clearing: list[str] = [line for line in launches if _clears_environment(_command_words(line))]
    assert clearing == [], clearing

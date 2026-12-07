# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages and Pillow (the
# `benchmarks` extra), absent in the default (extra-less) install the typecheck gate runs against.
"""EnigmaEval serves all 1,161 puzzles: the two tall Puzzle Potluck pictures are shrunk (OME-1978).

FEATURE: OME-1874 held three puzzles out, each over the 8,000,000-byte Case cap with its pictures
inline. OME-1970 PR 9 raised the cap to 28,000,000 bytes, and the team chose the host floor on
24-25 Nov 2026: a picture is at most 5,242,880 bytes of base64 and 8000 px a side.

- Puzzle Potluck rows 257 (``…20eb8``, 1548×9124 px, 9,690,687 bytes) and 258 (``…20eb0``,
  1486×10352 px, 11,996,751 bytes) are one picture each, over both limits, so the row shrinks
  them at Case Preparation: a Named Deviation, ``shrunk_picture_sample_ids``.
- PuzzledPint row 283 (``…20fa8``) is seven card scans, the largest 4.27 MB, 20.37 MB together:
  every scan fits and so does the Case, so it is served exactly as the authors' loader saves it.

INVARIANT pinned here: the row serves every row of the dataset, shrinks exactly the two Potluck
pictures and never touches row 283, and a Potluck-shaped Case passes the seal only after the
shrink. The sealed Case Digest pins the real bytes; the linux/amd64 re-seal is in the ledger.

Stand-ins: the tall picture is seeded noise (300×9000), which barely compresses, so it is over
both limits like the real strips without holding their 14 MB of pixels.
"""

from __future__ import annotations

import base64
import io
import random
from typing import Any

import pytest

pytest.importorskip("inspect_ai")
pytest.importorskip("PIL")

from inspect_ai.dataset import Sample  # noqa: E402
from PIL import Image  # noqa: E402

from screamingface_engine_inspect.benchmarks import _task_replay_pins  # noqa: E402
from screamingface_engine_inspect.local_tasks.enigmaeval import enigmaeval  # noqa: E402
from screamingface_engine_inspect.local_tasks.enigmaeval.enigmaeval import (  # noqa: E402
    record_to_sample,
)
from screamingface_engine_inspect.picture_input import (  # noqa: E402
    PictureCaseError,
    picture_case_text,
)
from screamingface_engine_inspect.prepare import TASK_REPLAY_CASES  # noqa: E402
from screamingface_engine_inspect.shrunk_pictures import with_shrunk_pictures  # noqa: E402

#: The two Puzzle Potluck puzzles whose one picture is over both per-picture limits.
POTLUCK_ROW_257: str = "69f3aee766ce8458f2f20eb8"
POTLUCK_ROW_258: str = "69f3aee766ce8458f2f20eb0"
#: The PuzzledPint puzzle of seven card scans, each within the limits.
PUZZLEDPINT_ROW_283: str = "69f3aee766ce8458f2f20fa8"


def _noise_strip(size: tuple[int, int]) -> Image.Image:
    """A stand-in tall RGB picture of seeded noise, as big in bytes as a real Potluck strip."""

    pixels: bytes = random.Random(1978).randbytes(size[0] * size[1] * 3)
    return Image.frombytes("RGB", size, pixels)


def _potluck_row(task_id: str, picture: Image.Image) -> dict[str, Any]:
    """A cais/EnigmaEval row shaped like the Potluck ones: text naming one picture, that picture."""

    return {
        "task_id": task_id,
        "category": "Puzzle Potluck",
        "question": "[Name] Stand-in\n[image_1]",
        "answer": "STAND-IN",
        "prev_answers": None,
        "images": [picture],
        "canary": "stand-in canary",
    }


def test_the_row_serves_every_puzzle_in_the_dataset() -> None:
    """1,161 Cases, nothing excluded. WHY pin the count to the Task's row count: adding Cases
    moves the Case Digest, so this is a new revision, and a count below the dataset's would mean
    a puzzle went missing again without a named exclusion."""

    spec = TASK_REPLAY_CASES["enigmaeval"]

    assert spec.excluded_sample_ids is None
    assert spec.case_count == enigmaeval.ROW_COUNT == 1161


def test_the_row_shrinks_exactly_the_two_potluck_pictures_and_never_row_283() -> None:
    """WHY row 283 stays out: its seven scans each fit the floor and the Case fits the
    28,000,000-byte cap, so shrinking them would change pictures the hosts already accept (and
    the deviation's stale check would refuse it at build anyway)."""

    spec = TASK_REPLAY_CASES["enigmaeval"]

    shrunk: tuple[str, ...] | None = spec.shrunk_picture_sample_ids
    assert shrunk is not None
    assert shrunk == (POTLUCK_ROW_257, POTLUCK_ROW_258)
    assert PUZZLEDPINT_ROW_283 not in shrunk


def test_the_shrink_rides_the_benchmark_identity_and_no_exclusion_does() -> None:
    """A Named Deviation is written on the Benchmark and included in its revision (CONTEXT.md)."""

    pins: tuple[str, ...] = _task_replay_pins(TASK_REPLAY_CASES["enigmaeval"])

    assert f"shrunk_picture_sample_ids={POTLUCK_ROW_258},{POTLUCK_ROW_257}" in pins
    assert not any(pin.startswith("excluded_sample_ids=") for pin in pins)


def test_both_potluck_shaped_cases_pass_the_seal_only_after_the_shrink() -> None:
    """Through the real Task's ``record_to_sample`` (the authors' PNG re-save), then the row's
    shrink, then the seal's per-picture floor: each raw strip is refused, each shrunk one sealed."""

    samples: list[Sample] = [
        record_to_sample(_potluck_row(task_id, _noise_strip((300, 9000))))
        for task_id in (POTLUCK_ROW_257, POTLUCK_ROW_258)
    ]
    for sample in samples:
        assert not isinstance(sample.input, str)
        with pytest.raises(PictureCaseError, match="case 1: picture 1"):
            picture_case_text(sample.input, case_id=1)

    spec = TASK_REPLAY_CASES["enigmaeval"]
    assert spec.shrunk_picture_sample_ids is not None
    shrunk_samples: list[Sample] = with_shrunk_pictures(spec.shrunk_picture_sample_ids, samples)

    for sample, shrunk in zip(samples, shrunk_samples, strict=True):
        assert not isinstance(sample.input, str) and not isinstance(shrunk.input, str)
        assert picture_case_text(shrunk.input, case_id=1) is not None
        # WHY: the deviation changes only the picture; the authors' prompts reach the seal as built.
        content: Any = shrunk.input[1].content
        original: Any = sample.input[1].content
        assert shrunk.input[0] == sample.input[0]
        assert content[0] == original[0]
        picture: bytes = base64.b64decode(content[1].image.partition(",")[2])
        assert Image.open(io.BytesIO(picture)).format == "PNG"


def test_the_shrunk_picture_is_one_resize_of_the_authors_picture() -> None:
    """INVARIANT: however many rounds the byte limit takes, the sealed picture is ONE LANCZOS
    resize of the picture the authors' loader saved, never a resize of an earlier shrunk copy.
    WHY: each resampling blurs a little more, and the Named Deviation says the picture is
    shrunk, not shrunk several times over. The stand-in strip is over 8000 px and still over
    the byte limit at 8000 px, so it takes the side step and then at least one byte round."""

    [sample] = [record_to_sample(_potluck_row(POTLUCK_ROW_258, _noise_strip((300, 9000))))]
    assert not isinstance(sample.input, str)
    authors_png: bytes = base64.b64decode(sample.input[1].content[1].image.partition(",")[2])

    [shrunk] = with_shrunk_pictures((POTLUCK_ROW_258,), [sample])

    assert not isinstance(shrunk.input, str)
    sealed_png: bytes = base64.b64decode(shrunk.input[1].content[1].image.partition(",")[2])
    sealed_size: tuple[int, int] = Image.open(io.BytesIO(sealed_png)).size
    # Still over the byte limit at 8000 px tall, so the byte rounds ran (Stage 2b).
    assert max(sealed_size) < 8000
    once: io.BytesIO = io.BytesIO()
    Image.open(io.BytesIO(authors_png)).resize(sealed_size, Image.Resampling.LANCZOS).save(
        once, format="PNG"
    )
    assert sealed_png == once.getvalue()

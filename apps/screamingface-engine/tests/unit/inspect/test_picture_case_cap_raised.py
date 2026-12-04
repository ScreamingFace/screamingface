# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""The importer seals a picture Case up to 28,000,000 bytes, and names the cap past it (OME-1970).

FEATURE (OME-1970 decision 9): the Case cap rose from 8,000,000 to 28,000,000 bytes, 2,000,000
under Vertex's 30,000,000-byte request limit, the smallest of any host OpenRouter can pick. The
per-picture floor (5,242,880 bytes of base64) is unchanged, so a Case only grows past 8 MB by
carrying several pictures. INVARIANT: a Case over the cap fails the import by name, never dropped.
"""

from __future__ import annotations

import base64

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai import Task  # noqa: E402
from inspect_ai.dataset import MemoryDataset, Sample  # noqa: E402
from inspect_ai.model import ChatMessageUser, ContentImage, ContentText  # noqa: E402
from inspect_ai.solver import multiple_choice  # noqa: E402

from screamingface_engine_inspect.capture import captured_case_records  # noqa: E402
from screamingface_engine_inspect.picture_input import (  # noqa: E402
    MAX_PICTURE_BASE64_BYTES,
    PictureCaseError,
)
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec  # noqa: E402

# WHY a PNG signature and zeros: the importer reads only the signature to name the type and
# never decodes a pixel, so a real image would prove nothing more.
_PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"
_UNSEALED: str = "0" * 64


def _picture(file_bytes: int) -> ContentImage:
    """A PNG of ``file_bytes`` bytes as a ``data:`` URI, the way inspect_evals writes one."""

    data: bytes = _PNG_SIGNATURE + b"\x00" * (file_bytes - len(_PNG_SIGNATURE))
    return ContentImage(image=f"data:image/png;base64,{base64.b64encode(data).decode('ascii')}")


def _case_input(pictures: list[ContentImage]) -> str:
    """The Case input the importer seals for one Sample: the pictures, then the question."""

    sample: Sample = Sample(
        input=[ChatMessageUser(content=[*pictures, ContentText(text="Solve the puzzle.")])],
        choices=["1", "2"],
        target="A",
        id=1,
    )
    task: Task = Task(dataset=MemoryDataset([sample]), solver=[multiple_choice()])
    spec: TaskReplayCasesSpec = TaskReplayCasesSpec(
        task="stand_in:task", case_count=1, case_digest=_UNSEALED
    )
    return captured_case_records(task, spec)[0]["case"]["input"]


def test_a_seven_picture_case_of_20_4_mb_is_sealed() -> None:
    # STORY: EnigmaEval's PuzzledPint row 283 carries seven pictures, about 20.4 MB inline, each
    # under the per-picture floor; the 8,000,000-byte cap held it out (OME-1874).
    case_input: str = _case_input([_picture(2_200_000)] * 7)

    assert 20_400_000 < len(case_input.encode("utf-8")) <= 28_000_000


def test_a_case_past_the_cap_is_refused_naming_28_000_000() -> None:
    # WHY six pictures at the floor: each fits its own limit (5,242,880 bytes of base64), and six
    # make 31,457,280 bytes, past the Case's.
    at_floor: int = MAX_PICTURE_BASE64_BYTES // 4 * 3

    with pytest.raises(PictureCaseError) as caught:
        _case_input([_picture(at_floor)] * 6)

    message: str = str(caught.value)
    assert message.startswith("case 1: the Case is ")
    assert message.endswith("bytes with its pictures inline; the limit is 28,000,000")

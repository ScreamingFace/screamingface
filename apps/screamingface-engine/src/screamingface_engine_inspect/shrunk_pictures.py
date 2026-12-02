# pyright: reportMissingImports=false
# WHY file-level: this module imports Pillow (the `benchmarks` extra) and reads inspect's
# Sample types, both absent in the default (extra-less) install the typecheck gate runs against.
"""A Named Deviation: shrink a named Sample's oversized picture before capture (OME-1970, OME-1978).

FEATURE: Task replay serves each picture exactly as the eval hands it over. A few are bigger
than some hosts accept. Think of it as a photocopier set to "fit to page", used on one named
page of the exam: the listed Sample's pictures whose long side is over 8000 px, or whose base64
is over 5,242,880 bytes (OME-1978), are scaled down until they fit both, aspect kept, and every
other Sample goes through untouched.

Stages of :func:`with_shrunk_pictures`, in execution order:

    Stage 1 — every listed id must name a Sample in the dataset, or the prepare stops.
    Stage 2 — each listed Sample: every ``data:`` URI picture in its messages is opened with
              Pillow. A picture within both per-picture limits of the hosts' floor (long side
              at most ``MAX_PICTURE_SIDE_PX``, base64 text at most ``MAX_PICTURE_BASE64_BYTES``)
              keeps its bytes. Any other is shrunk, aspect kept, and re-encoded as PNG with
              Pillow's defaults (lossless, same mode, same data URI label):
              2a — the side: resized with LANCZOS so its long side is at most 8000 px.
              2b — the bytes (OME-1978): while its base64 is still over 5,242,880, resized again
                   FROM THE ORIGINAL, the long side scaled by √(5,242,880 ÷ the size it has),
                   since a PNG's size grows about with its pixel count. Each round shrinks the
                   long side by at least 1 px, so it always ends.
    Stage 3 — a listed Sample with no picture over a limit stops the prepare: the deviation
              no longer describes the data and must be removed by hand.

Worked example, the one row that needs it (cais/hle row ``66f1b940f8bb4425f74e4299``, ``hle``
Case 250, ``hle_diamond`` Case 35): a 14950×2780 RGBA PNG becomes 8000×1488 (2780 × 8000 /
14950 = 1487.6, rounded). Claude then takes it (8000 px per side at most), and so does GPT's
patch count: 250 × 47 = 11,750 patches of 32 px, under its 30,000 (the original needed 40,716).
Its 8000 px copy is 671,068 bytes of base64, under 5,242,880, so Stage 2b never runs for it and
its bytes are what OME-1970 sealed.

Worked example for Stage 2b (EnigmaEval, Puzzle Potluck row 258, ``69f3aee766ce8458f2f20eb0``):
a 1486×10352 PNG, 11,996,751 bytes as the authors send it. 2a gives about 1148×8000, still over
5,242,880; 2b then scales the long side by √(5,242,880 ÷ its size) until it fits. The sizes it
ends at are in the ledger of the linux/amd64 seal. Claude reads at most a 2,576 px long edge
anyway (Anthropic's vision docs), so a Claude Candidate loses nothing it would have read; a model
that reads more pixels gets every pixel the floor lets through.

INVARIANT: the re-encode is deterministic for one Pillow build, so the Case Digest seals it;
Pillow's PNG bytes differ by platform, so a row using this is sealed on linux/amd64, as the
image build replays it.
"""

from __future__ import annotations

import base64
import io
import math
from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING, Any

# WHY import the limits: the seal check refuses a picture over either, so the size a picture
# shrinks to is those same numbers, defined once (8000 px, Claude's limit; on the 6 Nov 2026 prod
# HLE runs every Claude Candidate refused hle Case 250's 14950 px picture. 5,242,880 bytes of
# base64, Amazon Bedrock's limit, measured through OpenRouter on 24 and 26 Nov 2026).
from screamingface_engine_inspect.picture_input import (
    MAX_PICTURE_BASE64_BYTES,
    MAX_PICTURE_SIDE_PX,
)
from screamingface_engine_inspect.prepare import PrepareError

if TYPE_CHECKING:
    from inspect_ai.dataset import Sample
    from PIL import Image

#: The one picture format this deviation re-encodes. WHY only PNG: its re-encode is lossless;
#: JPEG or WebP would also need a chosen quality, a decision no row has made.
_SHRINKABLE_FORMAT: str = "PNG"

_DATA_URI_PREFIX: str = "data:"
_BASE64_MARKER: str = ";base64"


def shrunk_size(width: int, height: int, longest: int = MAX_PICTURE_SIDE_PX) -> tuple[int, int]:
    """The size a picture gets: unchanged when its long side is at most ``longest``, else its
    long side at ``longest``, aspect kept (14950×2780 → 8000×1488)."""

    if max(width, height) <= longest:
        return (width, height)
    scale: float = longest / max(width, height)
    if width >= height:
        return (longest, max(1, round(height * scale)))
    return (max(1, round(width * scale)), longest)


def with_shrunk_pictures(sample_ids: Collection[str], samples: Sequence[Sample]) -> list[Sample]:
    """Apply the named deviation: the listed Samples' oversized pictures shrunk, the rest as is.

    Args:
        sample_ids: inspect_evals Sample ids (``str(Sample.id)``) the row declares in
            ``shrunk_picture_sample_ids``; a list after the replay child's JSON round trip.
        samples: the Task's Samples after the row's exclusions, in the Task's order.

    Returns:
        The Samples in the same order: a listed one as a copy carrying its shrunk pictures, every
        other one the same object.

    Raises:
        PrepareError: a listed id names no Sample, a listed Sample has no picture over a limit,
            or its oversized picture is not a PNG.
    """

    # Stage 1 — WHY refuse a missing id (as excluded_sample_ids does): the list was written
    # against one revision's data; an id that matches nothing describes nothing we can check.
    present: set[str] = {str(sample.id) for sample in samples}
    missing: list[str] = sorted(set(sample_ids) - present)
    if missing:
        raise PrepareError(
            f"shrunk_picture_sample_ids {', '.join(missing)} are not in the dataset — the named "
            "deviation no longer matches the pinned Samples"
        )
    # Stages 2 and 3, per listed Sample.
    return [
        _sample_with_shrunk_pictures(sample) if str(sample.id) in sample_ids else sample
        for sample in samples
    ]


def _sample_with_shrunk_pictures(sample: Sample) -> Sample:
    """Stage 2 and 3 — copy one listed Sample with its oversized pictures shrunk, refusing a
    Sample that has none."""

    shrunk: int = 0
    messages: list[Any] = []
    for message in sample.input if not isinstance(sample.input, str) else ():
        if isinstance(message.content, str):
            messages.append(message)
            continue
        parts: list[Any] = []
        for part in message.content:
            image: str | None = getattr(part, "image", None) if part.type == "image" else None
            if image is not None:
                smaller: str = _shrunk_picture(image, str(sample.id))
                if smaller != image:
                    shrunk += 1
                    part = part.model_copy(update={"image": smaller})
            parts.append(part)
        messages.append(message.model_copy(update={"content": parts}))
    # Stage 3 — INVARIANT: a deviation that changes nothing is stale, never a silent no-op.
    if shrunk == 0:
        raise PrepareError(
            f"shrunk_picture_sample_ids {sample.id}: the Sample has no picture over "
            f"{MAX_PICTURE_SIDE_PX} px or {MAX_PICTURE_BASE64_BYTES:,} bytes of base64 — the "
            "named deviation no longer matches the pinned Samples"
        )
    return sample.model_copy(update={"input": messages})


def _shrunk_picture(image: str, sample_id: str) -> str:
    """One picture's data URI, shrunk when it is over a per-picture limit, else as given.

    WHY only data URIs: inspect_evals' hle hands its pictures over inline; a picture given as a
    file path or URL is left alone, and if it was the oversized one, Stage 3 refuses.
    """

    header, _, payload = image.partition(",")
    if not header.startswith(_DATA_URI_PREFIX) or not header.endswith(_BASE64_MARKER):
        return image
    # WHY lazy: Pillow is the `benchmarks` extra, installed only where Cases are prepared.
    from PIL import Image

    with Image.open(io.BytesIO(base64.b64decode(payload))) as original:
        size: tuple[int, int] = shrunk_size(*original.size)
        if size == original.size and len(payload) <= MAX_PICTURE_BASE64_BYTES:
            return image
        if original.format != _SHRINKABLE_FORMAT:
            raise PrepareError(
                f"shrunk_picture_sample_ids {sample_id}: the oversized picture is "
                f"{original.format}, and only a {_SHRINKABLE_FORMAT} is shrunk (a lossless "
                "re-encode); declare a quality before shrinking another format"
            )
        # Stage 2a — the side (HLE's picture ends here: one resize, the bytes OME-1970 sealed).
        encoded: str = _resized_png(original, size)
        # Stage 2b — the bytes. INVARIANT: every round resizes the ORIGINAL, never the last
        # copy, so the picture is resampled once, however many rounds it takes.
        while len(encoded) > MAX_PICTURE_BASE64_BYTES:
            longest: int = max(size)
            # WHY the square root: the byte count follows the pixel count, which is the long
            # side squared at a fixed aspect. WHY at least 1 px less: the loop must end (and 1 px
            # is the floor: a 1 px picture is far under any byte limit).
            ratio: float = math.sqrt(MAX_PICTURE_BASE64_BYTES / len(encoded))
            next_longest: int = max(1, min(longest - 1, math.floor(longest * ratio)))
            size = shrunk_size(*original.size, longest=next_longest)
            encoded = _resized_png(original, size)
    return f"{header},{encoded}"


def _resized_png(original: Image.Image, size: tuple[int, int]) -> str:
    """The picture resized with LANCZOS to ``size`` and saved as a PNG with Pillow's defaults,
    as base64 text (what the seal measures)."""

    from PIL import Image

    buffer: io.BytesIO = io.BytesIO()
    original.resize(size, Image.Resampling.LANCZOS).save(buffer, format=_SHRINKABLE_FORMAT)
    return base64.b64encode(buffer.getvalue()).decode("ascii")

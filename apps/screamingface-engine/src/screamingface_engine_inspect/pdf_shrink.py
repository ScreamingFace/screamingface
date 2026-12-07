# pyright: reportMissingImports=false
# WHY file-level: this module imports pypdf and Pillow (the `benchmarks` extra), absent in the
# default (extra-less) install the typecheck gate runs against.
"""Shrink a PDF's pictures, just enough for it to fit the per-PDF floor (OME-1875).

FEATURE: GDP.pdf sends each Case's PDF to the Candidate. Bedrock (reachable for any Claude call
through OpenRouter) refuses a PDF over 20,000,000 bytes of base64, 15,000,000 bytes of file, so
the importer refuses one too (``MAX_PDF_BASE64_BYTES``). 8 of GDP.pdf's 100 PDFs are over it.
The team decided on 24–25 Nov to shrink only those 8, starting at the resolution a provider
renders a page at and stepping down until each fits, and to record each Case's dpi as a
declared deviation. This module is that shrink; it changes pictures only. Text, fonts and
vector drawings keep their content, so the text a provider extracts is unchanged.

Stages of :func:`shrink_pdf_to_floor`, in execution order:

    Stage 1 — a PDF that already fits is returned as given (92 of GDP.pdf's 100).
    Stage 2 — lossless: pypdf rewrites it with duplicate objects merged, unreferenced objects
              dropped, page content streams and Flate pictures recompressed at zlib level 9.
              JBIG2 is never decoded (that needs an external binary; see
              :func:`~screamingface_engine_inspect.pdf_picture_streams.merge_duplicate_objects`).
              If that fits, it is returned (no picture changed).
    Stage 3 — the ladder, highest resolution first: for dpi in ``DPI_LADDER`` (300 … 100), for
              JPEG quality in ``QUALITY_LADDER`` (90, 85, 75), for mode in strict then recode:
              - only a picture of a kind the shrink knows is touched (an allowlist, see
                :func:`~screamingface_engine_inspect.pdf_picture_streams.is_known_picture_kind`);
                every other kind keeps its bytes;
              - every picture drawn above the dpi (its effective dpi, from where the page draws
                it, see ``pdf_placement``) is resampled with LANCZOS to that dpi;
              - in recode mode, every picture of 20,000 bytes or more that is already at or
                under the dpi is also re-encoded, at its own size;
              - each such picture is encoded as baseline JPEG at the quality, and, unless it
                was a JPEG or JPEG 2000 photo already, also as Flate; the smaller wins, and it
                replaces the picture only if it is smaller than the original stream
                (never-grow), so a flat diagram stays as it is;
              - a replaced picture's soft mask (its transparency) is resampled to the new size
                and kept lossless, again only if that is smaller;
              then Stage 2's lossless rewrite. The first step that fits is the result.
    Stage 4 — no step fits: :class:`PdfShrinkError`.
    Stage 5 — the rendered check: every page of the original and of the result is rendered and
              compared (``pdf_render_check``); a page that looks different is
              :class:`PdfShrinkError`. This is the one check that does not lean on this module's
              reading of the PDF format.

Worked example (GDP.pdf ``65993c56``, measured 2 Dec on pypdf 6.21.4 and Pillow 13.0.0):
34,255,289 bytes, 9 pages, 18 JPEG scans drawn at 599.2 dpi. Stage 2 gives 34,254,665 bytes,
still over. The first ladder step, 300 dpi, quality 90, strict, resamples all 18 scans to half
their pixels across (5099 → 2553 px) and gives 12,520,588 bytes, 16,694,120 as base64, under
20,000,000: the result is (300 dpi, quality 90, strict). A harder one, ``d8f1db78``: its 631
scanned strips are drawn at 218.7 dpi, so the 300 … 234 dpi steps change nothing in strict
mode, and recode at quality 75 still leaves 19,682,237 bytes; it first fits at 175 dpi,
quality 75 (13,247,298 bytes).

WHY write JPEG bytes into the existing picture stream instead of pypdf's
``ImageFile.replace()``: replace() swaps in a whole new object that Pillow's PDF writer builds,
which drops the picture's ``/SMask`` (its transparency) and its ICC colour profile.

INVARIANT: on one machine, the same input gives the same bytes (pypdf writes no timestamp or
random id here, and libjpeg and zlib are deterministic), because the result is sealed into a
Case Digest. Across machines it can differ, which is why pypdf and Pillow are pinned and the row
is sealed on linux/amd64 (measured 2 Dec on GDP.pdf's 8):
- a pypdf release: ``9aa846c0`` comes out 2,144 bytes apart on pypdf 6.21.4 and 7.2.0;
- the CPU: OpenJPEG 2.5.4 (inside Pillow 13.0.0) decodes a JPEG 2000 picture to different
  pixels on arm64 and x86_64, so ``cbbbf202`` is 5,283,690 bytes on macOS arm64 and 5,283,525
  in the linux/amd64 image. The other 7, with no JPEG 2000, are byte-identical on both.
"""

from __future__ import annotations

import io
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from pypdf import PdfReader, PdfWriter, apply_configuration
from pypdf.errors import PyPdfError

from screamingface_engine_inspect.pdf_picture_streams import (
    PICTURE_BUFFER_LIMIT,
    ZLIB_LEVEL,
    PdfShrinkError,
    decode_pixels,
    is_known_picture_kind,
    lanczos,
    merge_duplicate_objects,
    redeflate_pictures,
    resampled_mask,
    smallest_encoding,
    stream_filters,
    write_mask,
    write_picture,
)
from screamingface_engine_inspect.pdf_placement import (
    effective_dpi,
    image_xobjects,
    placed_sizes,
)
from screamingface_engine_inspect.pdf_render_check import refuse_pages_that_look_different
from screamingface_engine_inspect.picture_input import MAX_PDF_BASE64_BYTES

#: Target resolutions, highest first. 300 is above both providers' page renders (Claude up to
#: 2576 px on the long side, 234 dpi on an 11-inch page; Gemini up to 3072 px, 279 dpi); 234 is
#: Claude's; 100 is the lowest the team measured as still legible on GDP.pdf's scans.
DPI_LADDER: tuple[int, ...] = (300, 280, 250, 234, 200, 175, 150, 125, 100)
#: JPEG qualities tried at each dpi, best first.
QUALITY_LADDER: tuple[int, ...] = (90, 85, 75)
#: How a ladder step chooses pictures: ``strict`` touches only pictures drawn above the dpi;
#: ``recode`` also re-encodes the big ones already at or under it, at their own size.
ShrinkMode = Literal["strict", "recode"]
_MODES: tuple[ShrinkMode, ...] = ("strict", "recode")
#: What :attr:`ShrunkPdf.mode` says when no picture changed.
ResultMode = Literal["unchanged", "lossless", "strict", "recode"]

#: The smallest picture stream recode mode re-encodes. WHY: re-encoding icons cannot move a
#: multi-megabyte total, and every re-encode is a lossy change.
_RECODE_MIN_BYTES: int = 20_000
#: How far above the target dpi a picture must be before it is resampled. WHY: a placement
#: matrix rounds, so a picture meant for 300 dpi measures 300.3 and must not be resampled for it.
_DPI_TOLERANCE: float = 1.01
#: What a PDF that cannot be parsed makes pypdf, Pillow and zlib raise. WHY listed: a corrupted
#: download must stop the import with :class:`PdfShrinkError`, not a library traceback.
_UNREADABLE: tuple[type[Exception], ...] = (
    PyPdfError,
    OSError,
    zlib.error,
    KeyError,
    IndexError,
    TypeError,
    AttributeError,
    ValueError,
    RecursionError,
)


@dataclass(frozen=True)
class ShrunkPdf:
    """The PDF to seal, and how it was made (the Case's declared deviation).

    ``dpi`` and ``quality`` are the ladder step that fit, ``None`` when no picture changed;
    ``mode`` is ``unchanged`` (as given), ``lossless`` (rewritten, no picture changed), or the
    step's ``strict``/``recode``; ``original_bytes`` is the input's size.
    """

    data: bytes
    dpi: int | None
    quality: int | None
    mode: ResultMode
    original_bytes: int


@dataclass(frozen=True)
class _Step:
    """One ladder step: the target dpi, the JPEG quality, and which pictures it touches."""

    dpi: int
    quality: int
    mode: ShrinkMode


def shrink_pdf_to_floor(data: bytes, *, max_base64_bytes: int = MAX_PDF_BASE64_BYTES) -> ShrunkPdf:
    """The PDF as given if it fits, else the highest-resolution shrink of its pictures that does.

    Args:
        data: the PDF file's bytes.
        max_base64_bytes: the limit, counted as base64 the way the importer counts it
            (20,000,000 by default, so at most 15,000,000 bytes of file). Tests pass a small one.

    Returns:
        The bytes to seal and the step that made them (see :class:`ShrunkPdf`).

    Raises:
        PdfShrinkError: even 100 dpi at quality 75 is over the limit; or the PDF cannot be read;
            or a page of the result does not look like the original's.
    """

    # Stage 1 — INVARIANT: a PDF that fits is never rewritten, so 92 of 100 Cases carry
    # GDP.pdf's own bytes.
    if _base64_length(data) <= max_base64_bytes:
        return ShrunkPdf(data, None, None, "unchanged", len(data))
    try:
        # WHY a scoped configuration, not overwrite_configuration: the raised decode limit
        # applies to this shrink only, never to the rest of the import.
        # WHY no jbig2dec: pypdf decodes JBIG2 only by running that external binary, so a decode
        # would make the result depend on whether a machine has it (a Mac with Homebrew does,
        # the Engine image does not). With it switched off, any JBIG2 decode fails the same
        # everywhere.
        with apply_configuration(
            image_maximum_buffer_size=PICTURE_BUFFER_LIMIT,
            zlib_maximum_output_length=PICTURE_BUFFER_LIMIT,
            jbig2dec_binary=None,
        ):
            result: ShrunkPdf = _first_fit(data, max_base64_bytes)
    except PdfShrinkError:
        raise
    except _UNREADABLE as exc:
        raise PdfShrinkError(
            f"the PDF ({len(data):,} bytes) could not be read to shrink it: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    # Stage 5 — INVARIANT: no PDF is returned whose pages look different from the original's.
    refuse_pages_that_look_different(data, result.data)
    return result


def _first_fit(data: bytes, max_base64_bytes: int) -> ShrunkPdf:
    """Stages 2 to 4: the lossless rewrite if it fits, else the first ladder step that does."""

    builder: _ShrinkBuilder = _ShrinkBuilder(data)
    # Stage 2 — lossless only.
    shrunk: bytes = builder.build(None)
    if _base64_length(shrunk) <= max_base64_bytes:
        return ShrunkPdf(shrunk, None, None, "lossless", len(data))
    # Stage 3 — the ladder, highest resolution first; the first fit wins.
    for step in _ladder():
        shrunk = builder.build(step)
        if _base64_length(shrunk) <= max_base64_bytes:
            return ShrunkPdf(shrunk, step.dpi, step.quality, step.mode, len(data))
    # Stage 4 — nothing fits.
    raise PdfShrinkError(
        f"no picture shrink fits the PDF ({len(data):,} bytes) under {max_base64_bytes:,} bytes "
        f"of base64: at {DPI_LADDER[-1]} dpi, quality {QUALITY_LADDER[-1]}, it is still "
        f"{_base64_length(shrunk):,}"
    )


def _ladder() -> Iterator[_Step]:
    """Every step, in the order tried: dpi high → low, then quality, then strict → recode."""

    for dpi in DPI_LADDER:
        for quality in QUALITY_LADDER:
            for mode in _MODES:
                yield _Step(dpi, quality, mode)


def _base64_length(data: bytes) -> int:
    """The length of ``data`` as base64: 4 characters per 3 bytes, rounded up."""

    return 4 * ((len(data) + 2) // 3)


@dataclass
class _ShrinkBuilder:
    """Builds the PDF for one ladder step, remembering decoded and encoded pictures across steps.

    WHY remember: every step starts again from the original bytes, so most steps re-encode the
    same picture at the same size and quality; decoding and encoding are deterministic, so a
    remembered result is the same bytes, made once. AIDEV-NOTE: the decoded pictures stay in
    memory for the whole call (about 1.4 GB of pixels for ``65993c56``'s 18 scans).
    """

    original: bytes
    _decoded: dict[int, Any] = field(default_factory=dict)
    _encoded: dict[tuple[int, int, int, int], tuple[bytes, bool]] = field(default_factory=dict)
    _masks: dict[tuple[int, int, int], bytes | None] = field(default_factory=dict)
    _redeflated: dict[bytes, bytes | None] = field(default_factory=dict)
    _placements: dict[int, list[tuple[float, float]]] | None = None

    def build(self, step: _Step | None) -> bytes:
        """The original PDF with ``step``'s pictures shrunk (none when ``None``), rewritten
        losslessly (Stage 2)."""

        writer: Any = PdfWriter(clone_from=PdfReader(io.BytesIO(self.original)))
        if step is not None:
            self._shrink_pictures(writer, step)
        redeflate_pictures(writer, self._redeflated)
        for page in writer.pages:
            page.compress_content_streams(level=ZLIB_LEVEL)
        merge_duplicate_objects(writer)
        buffer: io.BytesIO = io.BytesIO()
        writer.write(buffer)
        return buffer.getvalue()

    def _shrink_pictures(self, writer: Any, step: _Step) -> None:
        """Stage 3 — resample and re-encode the pictures this step touches, never-grow."""

        # WHY measure once: placing pictures parses every page's content stream, 34 s a step on
        # GDP.pdf ``3f1222b4``'s vector-heavy 24×36 inch pages. INVARIANT that makes it safe:
        # every step clones the same original bytes, so object numbers and content streams are
        # the same, and content streams are only recompressed after this measurement.
        if self._placements is None:
            self._placements = placed_sizes(writer)
        sizes: dict[int, list[tuple[float, float]]] = self._placements
        pictures: dict[int, Any] = image_xobjects(writer)
        #: Object number → soft mask, for each mask whose picture this step replaced.
        masks: dict[int, Any] = {}
        for number, picture in pictures.items():
            target: tuple[int, int] | None = _target_size(picture, sizes.get(number), step)
            if target is None:
                continue
            pixels: Any = self._pixels(number, picture)
            if not self._replace(number, picture, pixels, target, step):
                continue
            if "/SMask" in picture:
                reference: Any = picture.raw_get("/SMask")
                masks[reference.idnum] = reference.get_object()
        self._resample_masks(pictures, masks)

    def _pixels(self, number: int, picture: Any) -> Any:
        """The picture decoded to RGB, L or CMYK pixels, its soft mask NOT folded in."""

        if number not in self._decoded:
            self._decoded[number] = decode_pixels(picture)
        return self._decoded[number]

    def _replace(
        self, number: int, picture: Any, pixels: Any, size: tuple[int, int], step: _Step
    ) -> bool:
        """Write the smaller of JPEG and Flate at ``size`` into the picture, if smaller than its
        original stream. Returns whether it was written."""

        key: tuple[int, int, int, int] = (number, size[0], size[1], step.quality)
        if key not in self._encoded:
            sized: Any = pixels if pixels.size == size else pixels.resize(size, lanczos())
            self._encoded[key] = smallest_encoding(sized, step.quality, stream_filters(picture))
        encoded, is_jpeg = self._encoded[key]
        # INVARIANT (never-grow): a picture is only ever replaced by something smaller.
        if len(encoded) >= len(picture._data):
            return False
        write_picture(picture, encoded, is_jpeg, pixels.mode, size)
        return True

    def _resample_masks(self, pictures: dict[int, Any], masks: dict[int, Any]) -> None:
        """Resample each soft mask in ``masks`` to its picture's new size, lossless, unless that
        is bigger.

        INVARIANT: a mask is resampled at most once a step, from the mask as the PDF has it.
        Two pictures may share one mask and get different sizes; the mask then takes the largest
        of its pictures' sizes (by pixel count; the first in page order on a tie), a picture this
        step left alone included. Resampling it once per picture would resample the second time
        from the first result, and the bytes would depend on the order.

        WHY may a mask keep its old size: PDF 1.4 allows a soft mask of other dimensions than its
        picture; GDP.pdf ``3f1222b4``'s masks are nearly black-and-white, and LANCZOS edges made
        some compress worse than the original.
        """

        sizes: dict[int, tuple[int, int]] = _largest_sharer_sizes(pictures, masks)
        for number, mask in masks.items():
            size: tuple[int, int] = sizes[number]
            if (int(mask["/Width"]), int(mask["/Height"])) == size:
                continue
            key: tuple[int, int, int] = (number, size[0], size[1])
            if key not in self._masks:
                self._masks[key] = resampled_mask(mask, size)
            resampled: bytes | None = self._masks[key]
            if resampled is not None:
                write_mask(mask, resampled, size)


def _largest_sharer_sizes(
    pictures: dict[int, Any], masks: dict[int, Any]
) -> dict[int, tuple[int, int]]:
    """For each soft mask in ``masks`` (by object number), the size of the largest picture that
    uses it, by pixel count; the first in page order on a tie."""

    sizes: dict[int, tuple[int, int]] = {}
    for picture in pictures.values():
        if "/SMask" not in picture:
            continue
        # WHY getattr: a mask written inside its picture's dictionary has no object number; it
        # cannot be shared, and no replaced picture's mask is one.
        number: int | None = getattr(picture.raw_get("/SMask"), "idnum", None)
        if number not in masks:
            continue
        size: tuple[int, int] = (int(picture["/Width"]), int(picture["/Height"]))
        largest: tuple[int, int] | None = sizes.get(number)
        if largest is None or size[0] * size[1] > largest[0] * largest[1]:
            sizes[number] = size
    return sizes


def _target_size(
    picture: Any, placements: list[tuple[float, float]] | None, step: _Step
) -> tuple[int, int] | None:
    """The pixel size ``step`` gives this picture, or ``None`` to leave it as it is.

    Example: 5099×5141 px drawn at 599.2 dpi, step 300 dpi → scale 300 / 599.2 → 2553×2574.
    """

    if not placements or not is_known_picture_kind(picture):
        return None
    width: int = int(picture["/Width"])
    height: int = int(picture["/Height"])
    dpi: float = effective_dpi(width, height, placements)
    if dpi > step.dpi * _DPI_TOLERANCE:
        scale: float = step.dpi / dpi
        return (max(1, round(width * scale)), max(1, round(height * scale)))
    recode: bool = step.mode == "recode" and len(picture._data) >= _RECODE_MIN_BYTES
    return (width, height) if recode else None


__all__ = [
    "DPI_LADDER",
    "QUALITY_LADDER",
    "PdfShrinkError",
    "ShrunkPdf",
    "shrink_pdf_to_floor",
]

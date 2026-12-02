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
              :func:`_merge_duplicate_objects`).
              If that fits, it is returned (no picture changed).
    Stage 3 — the ladder, highest resolution first: for dpi in ``DPI_LADDER`` (300 … 100), for
              JPEG quality in ``QUALITY_LADDER`` (90, 85, 75), for mode in strict then recode:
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
              then Stage 2's lossless rewrite. The first step that fits is returned.
    Stage 4 — no step fits: :class:`PdfShrinkError`.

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

INVARIANT: the same input gives the same bytes (pypdf writes no timestamp or random id here,
and libjpeg and zlib are deterministic), because the result is sealed into a Case Digest. The
bytes can differ between pypdf releases (``9aa846c0`` comes out 2,144 bytes apart on 6.21.4 and
7.2.0), which is why pypdf and Pillow are pinned and the row is sealed on linux/amd64.
"""

from __future__ import annotations

import io
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from pypdf import PdfReader, PdfWriter, apply_configuration
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    EncodedStreamObject,
    NameObject,
    NumberObject,
)

from screamingface_engine_inspect.pdf_placement import (
    effective_dpi,
    image_xobjects,
    placed_sizes,
)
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
#: Picture codings left alone: bilevel fax and JBIG2 scans are already 1 bit per pixel, and JPEG
#: would make them bigger and blurrier.
_SKIPPED_FILTERS: frozenset[str] = frozenset({"/CCITTFaxDecode", "/JBIG2Decode"})
#: The JPEG/JPEG 2000 codings. WHY: a picture that was one is a photo, and Flate never beats
#: JPEG on a photo, so its Flate candidate is not computed (it costs seconds per page scan).
_PHOTO_FILTERS: frozenset[str] = frozenset({"/DCTDecode", "/JPXDecode"})
#: pypdf refuses to decode a picture over 75,000,000 bytes of pixels. GDP.pdf's largest is
#: 6582×5111 RGBA, 134,567,208 bytes; this admits it with room, and only inside this module.
_PICTURE_BUFFER_LIMIT: int = 600_000_000
#: zlib's highest level: smallest output, still deterministic.
_ZLIB_LEVEL: int = 9
#: Device colour spaces by Pillow mode, for a picture whose own colour space no longer fits.
_DEVICE_SPACES: dict[str, str] = {"RGB": "/DeviceRGB", "L": "/DeviceGray", "CMYK": "/DeviceCMYK"}
#: Pillow writes CMYK JPEGs inverted (the Adobe convention); this /Decode turns them back.
_INVERTED_CMYK_DECODE: tuple[int, ...] = (1, 0, 1, 0, 1, 0, 1, 0)


class PdfShrinkError(ValueError):
    """No ladder step makes the PDF fit: the import stops rather than seal one a provider
    would refuse."""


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
        PdfShrinkError: even 100 dpi at quality 75 is over the limit.
    """

    # Stage 1 — INVARIANT: a PDF that fits is never rewritten, so 92 of 100 Cases carry
    # GDP.pdf's own bytes.
    if _base64_length(data) <= max_base64_bytes:
        return ShrunkPdf(data, None, None, "unchanged", len(data))
    # WHY a scoped configuration, not overwrite_configuration: the raised decode limit applies
    # to this shrink only, never to the rest of the import.
    # WHY no jbig2dec: pypdf decodes JBIG2 only by running that external binary, so a decode
    # would make the result depend on whether a machine has it (a Mac with Homebrew does, the
    # Engine image does not). With it switched off, any JBIG2 decode fails the same everywhere.
    with apply_configuration(
        image_maximum_buffer_size=_PICTURE_BUFFER_LIMIT,
        zlib_maximum_output_length=_PICTURE_BUFFER_LIMIT,
        jbig2dec_binary=None,
    ):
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
    _placements: dict[int, list[tuple[float, float]]] | None = None

    def build(self, step: _Step | None) -> bytes:
        """The original PDF with ``step``'s pictures shrunk (none when ``None``), rewritten
        losslessly (Stage 2)."""

        writer: Any = PdfWriter(clone_from=PdfReader(io.BytesIO(self.original)))
        if step is not None:
            self._shrink_pictures(writer, step)
        _redeflate_pictures(writer)
        for page in writer.pages:
            page.compress_content_streams(level=_ZLIB_LEVEL)
        _merge_duplicate_objects(writer)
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
        for number, picture in image_xobjects(writer).items():
            target: tuple[int, int] | None = _target_size(picture, sizes.get(number), step)
            if target is None:
                continue
            pixels: Any = self._pixels(number, picture)
            if not self._replace(number, picture, pixels, target, step):
                continue
            if "/SMask" in picture:
                self._resample_mask(picture, target)

    def _pixels(self, number: int, picture: Any) -> Any:
        """The picture decoded to RGB, L or CMYK pixels, its soft mask NOT folded in."""

        if number not in self._decoded:
            self._decoded[number] = _decode(picture)
        return self._decoded[number]

    def _replace(
        self, number: int, picture: Any, pixels: Any, size: tuple[int, int], step: _Step
    ) -> bool:
        """Write the smaller of JPEG and Flate at ``size`` into the picture, if smaller than its
        original stream. Returns whether it was written."""

        key: tuple[int, int, int, int] = (number, size[0], size[1], step.quality)
        if key not in self._encoded:
            sized: Any = pixels if pixels.size == size else pixels.resize(size, _lanczos())
            self._encoded[key] = _smallest_encoding(sized, step.quality, _filters(picture))
        encoded, is_jpeg = self._encoded[key]
        # INVARIANT (never-grow): a picture is only ever replaced by something smaller.
        if len(encoded) >= len(picture._data):
            return False
        _write_picture(picture, encoded, is_jpeg, pixels.mode, size)
        return True

    def _resample_mask(self, picture: Any, size: tuple[int, int]) -> None:
        """Resample the picture's soft mask to its new size, lossless, unless that is bigger.

        WHY may a mask keep its old size: PDF 1.4 allows a soft mask of other dimensions than its
        picture; GDP.pdf ``3f1222b4``'s masks are nearly black-and-white, and LANCZOS edges made
        some compress worse than the original.
        """

        reference: Any = picture.raw_get("/SMask")
        mask: Any = reference.get_object()
        if (int(mask["/Width"]), int(mask["/Height"])) == size:
            return
        key: tuple[int, int, int] = (reference.idnum, size[0], size[1])
        if key not in self._masks:
            self._masks[key] = _resampled_mask(mask, size)
        resampled: bytes | None = self._masks[key]
        if resampled is not None:
            _write_mask(mask, resampled, size)


def _target_size(
    picture: Any, placements: list[tuple[float, float]] | None, step: _Step
) -> tuple[int, int] | None:
    """The pixel size ``step`` gives this picture, or ``None`` to leave it as it is.

    Example: 5099×5141 px drawn at 599.2 dpi, step 300 dpi → scale 300 / 599.2 → 2553×2574.
    """

    if not placements or not _resamplable(picture):
        return None
    width: int = int(picture["/Width"])
    height: int = int(picture["/Height"])
    dpi: float = effective_dpi(width, height, placements)
    if dpi > step.dpi * _DPI_TOLERANCE:
        scale: float = step.dpi / dpi
        return (max(1, round(width * scale)), max(1, round(height * scale)))
    recode: bool = step.mode == "recode" and len(picture._data) >= _RECODE_MIN_BYTES
    return (width, height) if recode else None


def _resamplable(picture: Any) -> bool:
    """Whether a picture may be re-encoded at all: not a stencil mask (``/ImageMask``, 1 bit,
    painted in the fill colour) and not a bilevel fax or JBIG2 scan."""

    return not picture.get("/ImageMask") and not _SKIPPED_FILTERS & set(_filters(picture))


def _decode(picture: Any) -> Any:
    """Decode one picture with pypdf/Pillow, without its soft mask.

    A picture pypdf cannot decode raises, so the import stops: a picture skipped silently would
    leave the PDF over the floor, or shrunk differently from what the ladder reports.

    WHY lift /SMask off while decoding: pypdf folds a soft mask into an RGBA picture, and the
    mask is kept as its own stream here.
    """

    from PIL import Image  # WHY lazy: Pillow is the `benchmarks` extra.
    from pypdf.generic._image_xobject import _xobj_to_image

    # INVARIANT: the dictionary's key order is part of the written bytes, so /SMask goes back
    # where it was (a re-insert would move it last, and a picture decoded in one step but not
    # replaced would then differ from one never decoded).
    original_order: list[tuple[Any, Any]] = [
        (key, picture.raw_get(key)) for key in list(picture.keys())
    ]
    picture.pop("/SMask", None)
    try:
        if _filters(picture) == ["/FlateDecode", "/DCTDecode"]:
            pixels: Any = Image.open(io.BytesIO(zlib.decompress(picture._data)))
            pixels.load()
        else:
            pixels = _xobj_to_image(picture)[2]
    finally:
        picture.clear()
        for key, value in original_order:
            picture[key] = value
    if pixels.mode in ("RGBA", "LA"):
        pixels = pixels.convert("RGB" if pixels.mode == "RGBA" else "L")
    return pixels if pixels.mode in _DEVICE_SPACES else pixels.convert("RGB")


def _smallest_encoding(pixels: Any, quality: int, filters: list[str]) -> tuple[bytes, bool]:
    """The smaller of baseline JPEG at ``quality`` and Flate; ``(bytes, is_jpeg)``.

    WHY 4:2:0 and optimised Huffman tables: the smallest baseline JPEG Pillow writes; no EXIF or
    timestamp is written, so the bytes are deterministic.
    """

    buffer: io.BytesIO = io.BytesIO()
    pixels.save(
        buffer, "JPEG", quality=quality, optimize=True, subsampling=2 if pixels.mode == "RGB" else 0
    )
    jpeg: bytes = buffer.getvalue()
    if _PHOTO_FILTERS & set(filters):
        return (jpeg, True)
    flate: bytes = zlib.compress(pixels.tobytes(), _ZLIB_LEVEL)
    return (jpeg, True) if len(jpeg) <= len(flate) else (flate, False)


def _write_picture(
    picture: Any, encoded: bytes, is_jpeg: bool, mode: str, size: tuple[int, int]
) -> None:
    """Put the new pixels into the existing picture stream, keeping every other key (``/SMask``,
    ``/Intent``, an ICC colour space whose component count still matches)."""

    if not _keeps_icc_profile(picture, mode):
        picture[NameObject("/ColorSpace")] = NameObject(_DEVICE_SPACES[mode])
    if mode == "CMYK" and is_jpeg:
        picture[NameObject("/Decode")] = ArrayObject(
            [NumberObject(v) for v in _INVERTED_CMYK_DECODE]
        )
    else:
        picture.pop("/Decode", None)
    picture.pop("/DecodeParms", None)
    picture.pop("/SMaskInData", None)
    picture[NameObject("/Filter")] = NameObject("/DCTDecode" if is_jpeg else "/FlateDecode")
    picture[NameObject("/Width")] = NumberObject(size[0])
    picture[NameObject("/Height")] = NumberObject(size[1])
    picture[NameObject("/BitsPerComponent")] = NumberObject(8)
    picture._data = encoded
    picture.decoded_self = None


def _keeps_icc_profile(picture: Any, mode: str) -> bool:
    """Whether the picture's ICC colour space still describes pixels of this mode (same count of
    components: 3 for RGB, 1 for L, 4 for CMYK)."""

    space: Any = picture.get("/ColorSpace")
    space = space.get_object() if space is not None else None
    if not isinstance(space, list) or not space or space[0] != "/ICCBased":
        return False
    return int(space[1].get_object().get("/N", 0)) == len(mode)


def _resampled_mask(mask: Any, size: tuple[int, int]) -> bytes | None:
    """The soft mask's 8-bit grey pixels at ``size``, Flate level 9, or ``None`` when that is no
    smaller than the mask's stream as it is (never-grow)."""

    from pypdf.generic._image_xobject import _xobj_to_image

    pixels: Any = _xobj_to_image(mask)[2].convert("L").resize(size, _lanczos())
    resampled: bytes = zlib.compress(pixels.tobytes(), _ZLIB_LEVEL)
    return resampled if len(resampled) < len(mask._data) else None


def _write_mask(mask: Any, resampled: bytes, size: tuple[int, int]) -> None:
    """Put the resampled grey pixels into the existing soft-mask stream."""

    mask.pop("/DecodeParms", None)
    mask.pop("/Decode", None)
    mask[NameObject("/Filter")] = NameObject("/FlateDecode")
    mask[NameObject("/Width")] = NumberObject(size[0])
    mask[NameObject("/Height")] = NumberObject(size[1])
    mask[NameObject("/BitsPerComponent")] = NumberObject(8)
    mask[NameObject("/ColorSpace")] = NameObject("/DeviceGray")
    mask._data = resampled
    mask.decoded_self = None


def _redeflate_pictures(writer: Any) -> None:
    """Stage 2's lossless picture step: a plain Flate picture or mask recompressed at level 9,
    kept only when smaller (same pixels, fewer bytes)."""

    for picture in image_xobjects(writer).values():
        streams: list[Any] = [picture]
        if "/SMask" in picture:
            streams.append(picture["/SMask"].get_object())
        for stream in streams:
            if _filters(stream) != ["/FlateDecode"]:
                continue
            try:
                recompressed: bytes = zlib.compress(zlib.decompress(stream._data), _ZLIB_LEVEL)
            except zlib.error:
                continue  # WHY: a damaged Flate stream is left exactly as the producer wrote it.
            if len(recompressed) < len(stream._data):
                stream._data = recompressed
                stream.decoded_self = None


def _merge_duplicate_objects(writer: Any) -> None:
    """Stage 2's object step: pypdf merges identical objects and drops unreferenced ones.

    pypdf compares two streams by hashing their DECODED bytes, and decoding JBIG2 needs the
    ``jbig2dec`` binary. WHY a JBIG2 stream is hashed by its encoded bytes instead: that needs no
    binary, gives the same answer on every machine, and still merges byte-identical streams
    (GDP.pdf ``cbbbf202``'s one JBIG2 mask failed in the Engine image before this). The stand-in
    decoded copy is used for hashing only: pypdf writes a stream's encoded bytes.
    AIDEV-NOTE: ``_objects`` and ``decoded_self`` are pypdf internals, present in 6.21.4 and 7.2.0.
    """

    jbig2: list[Any] = [
        stream
        for stream in writer._objects
        if isinstance(stream, EncodedStreamObject)
        and "/JBIG2Decode" in _filters(stream)
        and stream.decoded_self is None
    ]
    for stream in jbig2:
        stand_in: Any = DecodedStreamObject()
        stand_in.set_data(stream._data)
        stream.decoded_self = stand_in
    writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    for stream in jbig2:
        stream.decoded_self = None


def _filters(stream: Any) -> list[str]:
    """The stream's filter chain, as a list of names (``[]`` when it has none)."""

    chain: Any = stream.get("/Filter")
    if chain is None:
        return []
    return [str(name) for name in chain] if isinstance(chain, list) else [str(chain)]


def _lanczos() -> Any:
    """Pillow's LANCZOS resampling filter (imported lazily: Pillow is the `benchmarks` extra)."""

    from PIL import Image

    return Image.Resampling.LANCZOS


__all__ = [
    "DPI_LADDER",
    "QUALITY_LADDER",
    "PdfShrinkError",
    "ShrunkPdf",
    "shrink_pdf_to_floor",
]

# pyright: reportMissingImports=false
# WHY file-level: this module imports pypdf and Pillow (the `benchmarks` extra), absent in the
# default (extra-less) install the typecheck gate runs against.
"""Read and rewrite one PDF picture stream in place, for the GDP.pdf shrink (OME-1875).

FEATURE: ``pdf_shrink`` decides WHICH pictures change and to what size; this module does the
per-stream work: decode a picture to pixels, encode new pixels as the smaller of JPEG and Flate,
write them into the picture's own stream (so its ``/SMask`` and ICC profile stay attached),
resample its soft mask, and the two lossless whole-PDF steps (re-deflate Flate pictures, merge
duplicate objects without ever decoding JBIG2).

INVARIANT: every function here is deterministic for one pypdf + Pillow + zlib build, because
the shrunk PDF is sealed into a Case Digest.
"""

from __future__ import annotations

import io
import zlib
from typing import Any

from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    EncodedStreamObject,
    NameObject,
    NumberObject,
)

from screamingface_engine_inspect.pdf_placement import image_xobjects

#: The JPEG/JPEG 2000 codings. WHY: a picture that was one is a photo, and Flate never beats
#: JPEG on a photo, so its Flate candidate is not computed (it costs seconds per page scan).
_PHOTO_FILTERS: frozenset[str] = frozenset({"/DCTDecode", "/JPXDecode"})
#: zlib's highest level: smallest output, still deterministic.
ZLIB_LEVEL: int = 9
#: Device colour spaces by Pillow mode, for a picture whose own colour space no longer fits.
_DEVICE_SPACES: dict[str, str] = {"RGB": "/DeviceRGB", "L": "/DeviceGray", "CMYK": "/DeviceCMYK"}
#: Pillow writes CMYK JPEGs inverted (the Adobe convention); this /Decode turns them back.
_INVERTED_CMYK_DECODE: tuple[int, ...] = (1, 0, 1, 0, 1, 0, 1, 0)


def decode_pixels(picture: Any) -> Any:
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
        if stream_filters(picture) == ["/FlateDecode", "/DCTDecode"]:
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


def smallest_encoding(pixels: Any, quality: int, filters: list[str]) -> tuple[bytes, bool]:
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
    flate: bytes = zlib.compress(pixels.tobytes(), ZLIB_LEVEL)
    return (jpeg, True) if len(jpeg) <= len(flate) else (flate, False)


def write_picture(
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


def resampled_mask(mask: Any, size: tuple[int, int]) -> bytes | None:
    """The soft mask's 8-bit grey pixels at ``size``, Flate level 9, or ``None`` when that is no
    smaller than the mask's stream as it is (never-grow)."""

    from pypdf.generic._image_xobject import _xobj_to_image

    pixels: Any = _xobj_to_image(mask)[2].convert("L").resize(size, lanczos())
    resampled: bytes = zlib.compress(pixels.tobytes(), ZLIB_LEVEL)
    return resampled if len(resampled) < len(mask._data) else None


def write_mask(mask: Any, resampled: bytes, size: tuple[int, int]) -> None:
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


def redeflate_pictures(writer: Any) -> None:
    """Stage 2's lossless picture step: a plain Flate picture or mask recompressed at level 9,
    kept only when smaller (same pixels, fewer bytes)."""

    for picture in image_xobjects(writer).values():
        streams: list[Any] = [picture]
        if "/SMask" in picture:
            streams.append(picture["/SMask"].get_object())
        for stream in streams:
            if stream_filters(stream) != ["/FlateDecode"]:
                continue
            try:
                recompressed: bytes = zlib.compress(zlib.decompress(stream._data), ZLIB_LEVEL)
            except zlib.error:
                continue  # WHY: a damaged Flate stream is left exactly as the producer wrote it.
            if len(recompressed) < len(stream._data):
                stream._data = recompressed
                stream.decoded_self = None


def merge_duplicate_objects(writer: Any) -> None:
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
        and "/JBIG2Decode" in stream_filters(stream)
        and stream.decoded_self is None
    ]
    for stream in jbig2:
        stand_in: Any = DecodedStreamObject()
        stand_in.set_data(stream._data)
        stream.decoded_self = stand_in
    writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    for stream in jbig2:
        stream.decoded_self = None


def stream_filters(stream: Any) -> list[str]:
    """The stream's filter chain, as a list of names (``[]`` when it has none)."""

    chain: Any = stream.get("/Filter")
    if chain is None:
        return []
    return [str(name) for name in chain] if isinstance(chain, list) else [str(chain)]


def lanczos() -> Any:
    """Pillow's LANCZOS resampling filter (imported lazily: Pillow is the `benchmarks` extra)."""

    from PIL import Image

    return Image.Resampling.LANCZOS


__all__ = [
    "ZLIB_LEVEL",
    "decode_pixels",
    "lanczos",
    "merge_duplicate_objects",
    "redeflate_pictures",
    "resampled_mask",
    "smallest_encoding",
    "stream_filters",
    "write_mask",
    "write_picture",
]

# pyright: reportMissingImports=false
# WHY file-level: this module imports pypdf and Pillow (the `benchmarks` extra), absent in the
# default (extra-less) install the typecheck gate runs against.
"""Read and rewrite one PDF picture stream in place, for the GDP.pdf shrink (OME-1875).

FEATURE: ``pdf_shrink`` decides WHICH pictures change and to what size; this module does the
per-stream work: decode a picture to pixels, encode new pixels as the smaller of JPEG and Flate,
write them into the picture's own stream (so its ``/SMask`` and ICC profile stay attached),
resample its soft mask, and the two lossless whole-PDF steps (re-deflate Flate pictures, merge
duplicate objects without ever decoding JBIG2). It also says which picture kinds the shrink
knows (:func:`is_known_picture_kind`); every other kind keeps its bytes.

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
#: The most bytes one picture or mask may inflate or decode to. pypdf's own limit is 75,000,000;
#: GDP.pdf's largest picture is 6582×5111 RGBA, 134,567,208 bytes, and this admits it with room.
PICTURE_BUFFER_LIMIT: int = 600_000_000
#: The filter chains the shrink re-encodes a picture from. WHY a closed list: these are the
#: chains GDP.pdf's 8 large PDFs use and the tests render; any other chain (LZW, ASCII85,
#: RunLength, CCITT fax, JBIG2) keeps its bytes.
_KNOWN_FILTER_CHAINS: frozenset[tuple[str, ...]] = frozenset(
    {
        (),
        ("/FlateDecode",),
        ("/DCTDecode",),
        ("/JPXDecode",),
        ("/FlateDecode", "/DCTDecode"),
    }
)
#: ICCBased component counts that map onto a Pillow mode: grey, RGB, CMYK.
_KNOWN_ICC_COMPONENTS: frozenset[int] = frozenset({1, 3, 4})
#: Pillow modes pypdf hands back for a known kind that are turned into RGB or L: a palette
#: picture (P), a 1-bit one (1), and one with an alpha channel pypdf added (RGBA, LA).
_CONVERTED_MODES: dict[str, str] = {"P": "RGB", "1": "RGB", "RGBA": "RGB", "LA": "L"}


class PdfShrinkError(ValueError):
    """The PDF cannot be shrunk to fit: no ladder step fits, it cannot be read, or a shrunk page
    no longer looks like the original. The import stops rather than seal such a PDF."""


def is_known_picture_kind(picture: Any) -> bool:
    """Whether the shrink knows how to decode this picture and write it back looking the same.

    INVARIANT (an allowlist, not a skip list): a picture is re-encoded only when every property
    below is one the shrink handles; any other kind, including one nobody thought of, keeps its
    bytes. The worst case is then a PDF that does not shrink enough and is refused by name at the
    floor, never a picture that silently looks different.

    Known: stored through one of ``_KNOWN_FILTER_CHAINS``; colour space DeviceGray, DeviceRGB,
    DeviceCMYK, ICCBased with 1, 3 or 4 components, or Indexed (a palette) over one of those; at
    most 8 bits per component. A JPEG 2000 picture may leave its colour space to its own data.

    Refused, each measured 2 Dec to come out visibly different (mean page difference, where an
    unchanged control is 0.1 of 255): a Separation spot colour (17.4), Lab (12.6), 16 bits per
    component (11.3), a colour-key ``/Mask`` array, which marks one exact colour as see-through
    and JPEG moves colours (2.6 Indexed, 0.9 RGB). Also refused, by reading the decoder: an
    Indexed picture with a ``/Decode`` other than the default (pypdf ignores it),
    ``/SMaskInData`` (transparency inside JPEG 2000 data), and a stencil ``/ImageMask``.
    """

    filters: tuple[str, ...] = tuple(stream_filters(picture))
    bits: Any = _entry(picture, "/BitsPerComponent")
    return (
        _is_stored_a_known_way(picture, filters)
        and (bits is None or int(bits) <= 8)
        and _has_known_colour_space(picture, filters, bits)
    )


def _is_stored_a_known_way(picture: Any, filters: tuple[str, ...]) -> bool:
    """Not a stencil, a listed filter chain, no colour-key ``/Mask`` array, no transparency
    inside its own data."""

    return (
        not picture.get("/ImageMask")
        and filters in _KNOWN_FILTER_CHAINS
        and not isinstance(_entry(picture, "/Mask"), list)
        and int(_entry(picture, "/SMaskInData") or 0) == 0
    )


def _has_known_colour_space(picture: Any, filters: tuple[str, ...], bits: Any) -> bool:
    """A device or ICCBased colour space, or a palette over one; none at all only for JPEG 2000,
    which may carry its colour space (and its bit depth) in its own data."""

    space: Any = _single(_entry(picture, "/ColorSpace"))
    is_jpeg_2000: bool = filters == ("/JPXDecode",)
    if space is None:
        return is_jpeg_2000
    if isinstance(space, list) and space and space[0] == "/Indexed":
        return bits is not None and _is_known_palette(picture, space, int(bits))
    return (bits is not None or is_jpeg_2000) and _is_direct_colour_space(space)


def _is_known_palette(picture: Any, space: Any, bits: int) -> bool:
    """An Indexed colour space over a device or ICCBased one, read with the default ``/Decode``
    (``[0 2^bits − 1]``: index i picks palette entry i)."""

    decode: Any = _entry(picture, "/Decode")
    return (
        len(space) >= 2
        and _is_direct_colour_space(_single(space[1].get_object()))
        and (decode is None or [float(v) for v in decode] == [0.0, float(2**bits - 1)])
    )


def _entry(stream: Any, key: str) -> Any:
    """One dictionary entry with an indirect reference followed, or ``None`` when absent."""

    return stream[key] if key in stream else None


def _single(space: Any) -> Any:
    """A colour space written as a one-item array (``[/DeviceRGB]``) as the bare name."""

    if isinstance(space, list) and len(space) == 1:
        return space[0].get_object()
    return space


def _is_direct_colour_space(space: Any) -> bool:
    """Whether ``space`` is a device colour space or ICCBased with 1, 3 or 4 components."""

    if isinstance(space, list):
        if len(space) < 2 or space[0] != "/ICCBased":
            return False
        return int(space[1].get_object().get("/N", 0)) in _KNOWN_ICC_COMPONENTS
    return str(space) in _DEVICE_SPACES.values()


def decode_pixels(picture: Any) -> Any:
    """Decode one picture with pypdf/Pillow, without its soft mask.

    A picture pypdf cannot decode raises, so the import stops: a picture skipped silently would
    leave the PDF over the floor, or shrunk differently from what the ladder reports.

    WHY lift /SMask off while decoding: pypdf folds a soft mask into an RGBA picture, and the
    mask is kept as its own stream here.

    WHY a JPEG stored inside Flate is decoded here and not by pypdf: pypdf re-saves a JPEG before
    handing back its pixels; GDP.pdf ``3f1222b4`` has 119 such pictures and this reads each once.
    pypdf applies the picture's ``/Decode`` on its own path, so this path applies it too
    (:func:`_decoded_jpeg`).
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
            pixels: Any = Image.open(io.BytesIO(inflate(picture._data)))
            pixels.load()
            pixels = _decoded_jpeg(pixels, _entry(picture, "/Decode"))
        else:
            pixels = _xobj_to_image(picture)[2]
    finally:
        picture.clear()
        for key, value in original_order:
            picture[key] = value
    if pixels.mode in _DEVICE_SPACES:
        return pixels
    # INVARIANT: only the modes a known kind decodes to are converted; any other (16-bit, Lab,
    # float) would be turned into RGB with the wrong colours, so it stops the import instead.
    if pixels.mode not in _CONVERTED_MODES:
        raise PdfShrinkError(
            f"a picture decoded to Pillow mode {pixels.mode!r}, which the shrink cannot write back"
        )
    return pixels.convert(_CONVERTED_MODES[pixels.mode])


def _decoded_jpeg(pixels: Any, decode: Any) -> Any:
    """Apply a JPEG picture's ``/Decode`` array to the pixels Pillow read from it.

    ``/Decode`` holds one ``[min max]`` pair per component and maps a stored sample ``s``
    (0 … 1) to ``min + s × (max − min)``; without it the pair is ``[0 1]`` and nothing changes.
    Pillow hands a CMYK JPEG back inverted (it assumes Adobe's convention, ``255 − stored``), so
    for CMYK each pair is applied swapped, which undoes that.

    Example: a grey JPEG with ``/Decode [1 0]``, stored sample 200 → 255 × (1 + 200/255 × (0 − 1))
    = 55. A CMYK JPEG with no ``/Decode``: Pillow gives 55 for a stored 200, the swapped default
    pair ``[1 0]`` gives 200 back.
    """

    bands: int = len(pixels.getbands())
    pairs: list[float] = [float(v) for v in decode] if decode is not None else [0.0, 1.0] * bands
    if len(pairs) != 2 * bands:
        raise PdfShrinkError(
            f"a JPEG picture with {bands} components has a /Decode array of {len(pairs)} numbers"
        )
    if pixels.mode == "CMYK":
        pairs = [value for i in range(0, len(pairs), 2) for value in (pairs[i + 1], pairs[i])]
    if pairs == [0.0, 1.0] * bands:
        return pixels
    table: list[int] = []
    for band in range(bands):
        low, high = pairs[2 * band], pairs[2 * band + 1]
        table += [
            max(0, min(255, round(255 * (low + sample / 255 * (high - low)))))
            for sample in range(256)
        ]
    return pixels.point(table)


def inflate(data: bytes) -> bytes:
    """Inflate one Flate stream, refusing output over ``PICTURE_BUFFER_LIMIT`` bytes.

    WHY bounded: Deflate expands about 1000 to 1, so a 15 MB stream can ask for about 15 GB and
    get the import killed for memory with no named error.

    Raises:
        PdfShrinkError: the stream inflates past the limit.
        zlib.error: the stream is damaged or cut short (as ``zlib.decompress`` raises).
    """

    inflater: Any = zlib.decompressobj()
    # One byte over the limit is asked for, so "exactly the limit" and "more" can be told apart.
    inflated: bytes = inflater.decompress(data, PICTURE_BUFFER_LIMIT + 1)
    if len(inflated) > PICTURE_BUFFER_LIMIT:
        raise PdfShrinkError(
            f"a picture stream of {len(data):,} bytes inflates past {PICTURE_BUFFER_LIMIT:,} bytes"
        )
    if not inflater.eof:
        raise zlib.error("incomplete or truncated stream")
    return inflated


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
    smaller than the mask's stream as it is (never-grow). ``mask`` must be the mask as the PDF
    has it, never one already resampled."""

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


def redeflate_pictures(writer: Any, remembered: dict[bytes, bytes | None]) -> None:
    """Stage 2's lossless picture step: a plain Flate picture or mask recompressed at level 9,
    kept only when smaller (same pixels, fewer bytes).

    ``remembered`` maps a stream's bytes to its smaller recompression, or ``None`` when there is
    none. WHY: every ladder step starts from the original bytes, so the same stream comes back
    up to 55 times, and level 9 on a large picture takes seconds; the caller keeps one dictionary
    for the whole shrink.
    """

    for picture in image_xobjects(writer).values():
        streams: list[Any] = [picture]
        if "/SMask" in picture:
            streams.append(picture["/SMask"].get_object())
        for stream in streams:
            if stream_filters(stream) != ["/FlateDecode"]:
                continue
            data: bytes = stream._data
            if data not in remembered:
                remembered[data] = _recompressed(data)
            recompressed: bytes | None = remembered[data]
            if recompressed is not None:
                stream._data = recompressed
                stream.decoded_self = None


def _recompressed(data: bytes) -> bytes | None:
    """One Flate stream at level 9, or ``None`` when that is no smaller or the stream is
    damaged (a damaged stream is left exactly as the producer wrote it)."""

    try:
        recompressed: bytes = zlib.compress(inflate(data), ZLIB_LEVEL)
    except zlib.error:
        return None
    return recompressed if len(recompressed) < len(data) else None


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
    "PICTURE_BUFFER_LIMIT",
    "ZLIB_LEVEL",
    "PdfShrinkError",
    "decode_pixels",
    "inflate",
    "is_known_picture_kind",
    "lanczos",
    "merge_duplicate_objects",
    "redeflate_pictures",
    "resampled_mask",
    "smallest_encoding",
    "stream_filters",
    "write_mask",
    "write_picture",
]

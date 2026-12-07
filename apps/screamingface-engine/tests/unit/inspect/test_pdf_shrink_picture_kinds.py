# pyright: reportMissingImports=false
# WHY file-level: pypdf, pypdfium2 and Pillow are the `benchmarks` extra, absent in the default
# (extra-less) install the typecheck gate runs against.
"""The GDP.pdf shrink never seals a picture that looks different from the original (OME-1875).

FEATURE: the shrink re-encodes pictures. A picture can decode "successfully" to the wrong pixels
(inverted, tinted, its transparency lost); it is smaller, so every size check accepts it.

INVARIANTS pinned here:
- an allowlist: a picture of a kind the shrink does not know keeps its bytes;
- a JPEG stored inside Flate has its ``/Decode`` array applied, like every other picture;
- the rendered check: a result whose page looks different from the original's is refused, and
  the shrink runs that check on what it returns;
- a soft mask shared by two pictures is resampled once, from the mask as the PDF has it.

Stand-ins: PDFs built by ``pdf_shrink_helpers``, with the limit lowered to match.
"""

from __future__ import annotations

import io
import random
import zlib
from collections.abc import Callable
from typing import Any

import pytest

pytest.importorskip("pypdf")
pytest.importorskip("PIL")
pytest.importorskip("pypdfium2")

from pdf_shrink_helpers import b64_len, image, images, noise_rgb, pdf, soft_rgb  # noqa: E402
from PIL import Image, ImageChops, ImageOps, ImageStat  # noqa: E402
from pypdf import PdfReader, PdfWriter  # noqa: E402
from pypdf.generic import (  # noqa: E402
    ArrayObject,
    ByteStringObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from screamingface_engine_inspect import pdf_shrink  # noqa: E402
from screamingface_engine_inspect.pdf_render_check import (  # noqa: E402
    refuse_pages_that_look_different,
)
from screamingface_engine_inspect.pdf_shrink import (  # noqa: E402
    PdfShrinkError,
    ShrunkPdf,
    shrink_pdf_to_floor,
)

#: The side, in pixels, of every picture the allowlist test expects to be left alone. Drawn at
#: half an inch it is 600 dpi, so every ladder step would resample it if the shrink touched it.
_SIDE: int = 300


def _numbers(*values: int) -> ArrayObject:
    """A PDF array of integers."""

    return ArrayObject([NumberObject(value) for value in values])


def _noise(channels: int, seed: int) -> bytes:
    """``_SIDE`` × ``_SIDE`` pixels of seeded noise, ``channels`` bytes each."""

    return noise_rgb(_SIDE, _SIDE * channels, seed)[: _SIDE * _SIDE * channels]


def _separation() -> StreamObject:
    """A spot colour (a named ink) with a function that turns its tint into CMYK."""

    tint: DictionaryObject = DictionaryObject(
        {
            NameObject("/FunctionType"): NumberObject(2),
            NameObject("/Domain"): _numbers(0, 1),
            NameObject("/C0"): _numbers(0, 0, 0, 0),
            NameObject("/C1"): _numbers(0, 1, 1, 0),
            NameObject("/N"): NumberObject(1),
        }
    )
    space: ArrayObject = ArrayObject(
        [NameObject("/Separation"), NameObject("/SpotRed"), NameObject("/DeviceCMYK"), tint]
    )
    return image(_SIDE, _SIDE, _noise(1, seed=21), space)


def _lab() -> StreamObject:
    """CIE Lab: lightness plus two colour axes, not red, green and blue."""

    white: ArrayObject = ArrayObject([FloatObject(0.9505), FloatObject(1.0), FloatObject(1.089)])
    details: DictionaryObject = DictionaryObject(
        {NameObject("/WhitePoint"): white, NameObject("/Range"): _numbers(-100, 100, -100, 100)}
    )
    return image(_SIDE, _SIDE, _noise(3, seed=22), ArrayObject([NameObject("/Lab"), details]))


def _sixteen_bit() -> StreamObject:
    """RGB with two bytes per component."""

    picture: StreamObject = image(_SIDE, _SIDE, _noise(6, seed=23), NameObject("/DeviceRGB"))
    picture[NameObject("/BitsPerComponent")] = NumberObject(16)
    return picture


def _rgb_with_a_colour_key() -> StreamObject:
    """RGB whose ``/Mask`` array marks exactly white as see-through."""

    picture: StreamObject = image(_SIDE, _SIDE, _noise(3, seed=24), NameObject("/DeviceRGB"))
    picture[NameObject("/Mask")] = _numbers(255, 255, 255, 255, 255, 255)
    return picture


def _palette() -> ArrayObject:
    """An Indexed colour space: 256 RGB colours, one byte per pixel picks one."""

    colours: bytes = bytes(v for i in range(256) for v in (i, 255 - i, (i * 7) % 256))
    return ArrayObject(
        [
            NameObject("/Indexed"),
            NameObject("/DeviceRGB"),
            NumberObject(255),
            ByteStringObject(colours),
        ]
    )


def _indexed_with_a_colour_key() -> StreamObject:
    """A palette picture whose ``/Mask`` array marks palette entries 0 to 40 as see-through."""

    picture: StreamObject = image(_SIDE, _SIDE, _noise(1, seed=25), _palette())
    picture[NameObject("/Mask")] = _numbers(0, 40)
    return picture


def _indexed_with_a_reversing_decode() -> StreamObject:
    """A palette picture whose ``/Decode`` reads the palette backwards (pypdf ignores it)."""

    picture: StreamObject = image(_SIDE, _SIDE, _noise(1, seed=26), _palette())
    picture[NameObject("/Decode")] = _numbers(255, 0)
    return picture


def _hex_inside_flate() -> StreamObject:
    """Plain RGB, stored through a filter chain the shrink does not list (ASCIIHex, then Flate)."""

    picture: StreamObject = image(_SIDE, _SIDE, _noise(3, seed=27), NameObject("/DeviceRGB"))
    picture._data = picture._data.hex().encode("ascii") + b">"
    picture[NameObject("/Filter")] = ArrayObject(
        [NameObject("/ASCIIHexDecode"), NameObject("/FlateDecode")]
    )
    return picture


def _named_resource_space() -> StreamObject:
    """A colour space given as a name that is none of the three device spaces."""

    return image(_SIDE, _SIDE, _noise(3, seed=28), NameObject("/Cs1"))


_UNKNOWN_KINDS: dict[str, Callable[[], StreamObject]] = {
    "named-resource-space": _named_resource_space,
    "separation": _separation,
    "lab": _lab,
    "16-bit": _sixteen_bit,
    "rgb-colour-key": _rgb_with_a_colour_key,
    "indexed-colour-key": _indexed_with_a_colour_key,
    "indexed-reversing-decode": _indexed_with_a_reversing_decode,
    "hex-inside-flate": _hex_inside_flate,
}


@pytest.mark.parametrize("kind", sorted(_UNKNOWN_KINDS))
def test_a_picture_kind_the_shrink_does_not_know_keeps_its_bytes(kind: str) -> None:
    """INVARIANT (the allowlist): the shrink touches only picture kinds it knows how to write
    back looking the same. Each kind here once came out visibly different with no error (a spot
    colour as an inverted grey ramp, Lab as solid black, 16-bit in the wrong colours, a
    colour-key mask with its transparency lost), or is one the decoder is known to misread.

    The noise photo beside it forces a shrink; the unknown picture must come out with the same
    pixels, size, coding and colour space. It is noise at 600 dpi, so a shrink that touched it
    would replace it at every ladder step.
    """

    unknown: StreamObject = _UNKNOWN_KINDS[kind]()
    photo: StreamObject = image(1200, 600, noise_rgb(1200, 600, seed=3), NameObject("/DeviceRGB"))
    original: bytes = pdf([(unknown, 0.5, 0.5), (photo, 2.0, 1.0)])
    before: Any = images(original)[0]

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)

    after: Any = images(result.data)[0]
    for key in ("/Width", "/Height", "/BitsPerComponent", "/Filter", "/ColorSpace", "/Mask"):
        assert repr(after.get(key)) == repr(before.get(key)), key
    assert repr(after.get("/Decode")) == repr(before.get("/Decode"))
    assert after.get_data() == before.get_data()
    assert int(images(result.data)[1]["/Width"]) < 1200


def test_a_jpeg_2000_picture_that_decodes_to_16_bits_stops_the_import_by_name() -> None:
    """A JPEG 2000 picture may leave its colour space and bit depth to its own data (4 of
    GDP.pdf ``cbbbf202``'s 6 do), so the allowlist cannot see a 16-bit one before decoding it.
    INVARIANT: pixels in a mode the shrink cannot write back stop the import; turning them into
    8-bit RGB, as the shrink once did, writes the wrong brightness with no error.
    """

    sixteen: io.BytesIO = io.BytesIO()
    Image.frombytes("I;16", (_SIDE, _SIDE), _noise(2, seed=29)).save(sixteen, "JPEG2000")
    picture: StreamObject = image(_SIDE, _SIDE, b"", NameObject("/DeviceGray"))
    del picture["/ColorSpace"]
    del picture["/BitsPerComponent"]
    picture._data = sixteen.getvalue()
    picture[NameObject("/Filter")] = NameObject("/JPXDecode")
    photo: StreamObject = image(1200, 600, noise_rgb(1200, 600, seed=3), NameObject("/DeviceRGB"))
    original: bytes = pdf([(picture, 0.5, 0.5), (photo, 2.0, 1.0)])

    with pytest.raises(PdfShrinkError, match="Pillow mode 'I;16'"):
        shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)


def _gradient(channels: int, side: int = 600) -> bytes:
    """A ramp, across in the even channels and down in the odd ones, with a little seeded noise
    (a perfectly smooth ramp is a 2 KB JPEG that nothing can halve)."""

    rng: random.Random = random.Random(channels)
    return bytes(
        max(0, min(255, (x if channel % 2 == 0 else y) * 255 // side + rng.randint(-6, 6)))
        for y in range(side)
        for x in range(side)
        for channel in range(channels)
    )


def _jpeg_inside_flate(mode: str, colour_space: str, decode: ArrayObject | None) -> StreamObject:
    """A 600×600 gradient saved as JPEG, then deflated: the ``[/FlateDecode /DCTDecode]`` chain
    119 pictures of GDP.pdf ``3f1222b4`` use."""

    jpeg: io.BytesIO = io.BytesIO()
    Image.frombytes(mode, (600, 600), _gradient(len(mode))).save(jpeg, "JPEG", quality=95)
    picture: StreamObject = image(600, 600, jpeg.getvalue(), NameObject(colour_space))
    picture[NameObject("/Filter")] = ArrayObject(
        [NameObject("/FlateDecode"), NameObject("/DCTDecode")]
    )
    if decode is not None:
        picture[NameObject("/Decode")] = decode
    return picture


def _mean_gap(first: Any, second: Any) -> float:
    """The mean difference between two pictures' pixels, 0 … 255, over all channels."""

    stat: Any = ImageStat.Stat(ImageChops.difference(first, second))
    return sum(stat.mean) / len(stat.mean)


def test_a_grey_jpeg_inside_flate_has_its_inverting_decode_applied() -> None:
    """``/Decode [1 0]`` on a grey picture means "show every sample inverted". The shrink
    removes ``/Decode`` from a picture it rewrites, so the pixels it writes must already be
    inverted. They were not on the JPEG-inside-Flate path: the picture came out as its own
    negative (page difference 14.4 of 255, where an unchanged control is 0.1).

    Stand-in: a grey ramp, 600 dpi; what the page shows is the ramp inverted.
    """

    picture: StreamObject = _jpeg_inside_flate("L", "/DeviceGray", decode=_numbers(1, 0))
    original: bytes = pdf([(picture, 1.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)

    after: Any = images(result.data)[0]
    assert "/Decode" not in after
    written: Any = Image.open(io.BytesIO(after.get_data()))
    shown: Any = ImageOps.invert(Image.frombytes("L", (600, 600), _gradient(1)))
    assert _mean_gap(written, shown.resize(written.size)) < 3.0


def test_a_cmyk_jpeg_inside_flate_keeps_its_colours() -> None:
    """A CMYK JPEG with no ``/Decode`` is shown with the samples as stored. Pillow reads a CMYK
    JPEG inverted (Adobe's convention) and writes it inverted with a ``/Decode`` that turns it
    back, so the pixels in between must be the samples as stored; on the JPEG-inside-Flate path
    they were Pillow's inverted ones, and the picture came out as its negative (page difference
    11.8 of 255).

    Stand-in: Pillow saves the ramp inverted, so the page shows the ramp's negative; the result,
    read through its own ``/Decode [1 0 …]``, must show that same negative.
    """

    picture: StreamObject = _jpeg_inside_flate("CMYK", "/DeviceCMYK", decode=None)
    original: bytes = pdf([(picture, 1.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)

    after: Any = images(result.data)[0]
    assert [int(value) for value in after["/Decode"]] == [1, 0, 1, 0, 1, 0, 1, 0]
    # Pillow un-inverts on reading, exactly what the result's /Decode tells a PDF reader to do.
    written: Any = Image.open(io.BytesIO(after.get_data()))
    shown: Any = Image.frombytes("CMYK", (600, 600), _gradient(4)).point(lambda v: 255 - v)
    assert _mean_gap(written, shown.resize(written.size)) < 3.0


def _ramp_pdf(inverted: bool) -> bytes:
    """One page with a 300×300 grey ramp drawn at 2×2 inches, or its negative."""

    ramp: Any = Image.frombytes("L", (300, 300), _gradient(1, side=300))
    raw: bytes = (ImageOps.invert(ramp) if inverted else ramp).tobytes()
    return pdf([(image(300, 300, raw, NameObject("/DeviceGray")), 2.0, 2.0)])


def test_a_page_that_looks_different_is_refused_and_the_same_page_is_not() -> None:
    """The rendered check is the one that does not lean on the shrink's own reading of the PDF
    format: PDFium draws both PDFs. A page whose picture became its negative is refused by page
    number; the same PDF against itself passes."""

    original: bytes = _ramp_pdf(inverted=False)

    refuse_pages_that_look_different(original, original)
    with pytest.raises(PdfShrinkError, match="page 1 of the shrunk PDF looks different"):
        refuse_pages_that_look_different(original, _ramp_pdf(inverted=True))


def test_a_result_with_another_page_count_is_refused() -> None:
    """A shrink must never drop or add a page."""

    one_page: bytes = _ramp_pdf(inverted=False)
    writer: PdfWriter = PdfWriter(clone_from=PdfReader(io.BytesIO(one_page)))
    writer.add_blank_page(width=612, height=792)
    two_pages: io.BytesIO = io.BytesIO()
    writer.write(two_pages)

    with pytest.raises(PdfShrinkError, match="2 pages, the original 1"):
        refuse_pages_that_look_different(one_page, two_pages.getvalue())


def test_the_shrink_runs_the_rendered_check_on_what_it_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INVARIANT: the rendered check is a gate inside the shrink, not a report beside it. A
    picture decoder that hands back wrong pixels, the mistake no size check can see, must stop
    the shrink.

    Stand-in: ``decode_pixels`` is replaced by one that returns every picture as its negative.
    """

    real_decode: Callable[[Any], Any] = pdf_shrink.decode_pixels
    monkeypatch.setattr(pdf_shrink, "decode_pixels", lambda p: ImageOps.invert(real_decode(p)))
    photo: StreamObject = image(600, 600, soft_rgb(600, 600, seed=31), NameObject("/DeviceRGB"))
    original: bytes = pdf([(photo, 2.0, 2.0)])

    with pytest.raises(PdfShrinkError, match="looks different from the original"):
        shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)


def test_a_soft_mask_shared_by_two_pictures_is_resampled_once_from_the_original() -> None:
    """Two pictures may share one soft mask and be shrunk to different sizes. INVARIANT: the
    mask is resampled at most once, from the mask as the PDF has it, to the largest of its
    pictures' sizes. Resampling it once per picture resampled the second time from the first
    result, and left the larger picture with a mask smaller than itself.

    Stand-in: the same 600×300 mask on a photo drawn at 600 dpi (halved to 300×150 by the first
    step) and on one drawn at 300 dpi (it keeps 600×300). The mask must keep 600×300 and its
    pixels, the larger picture's size.
    """

    mask_raw: bytes = noise_rgb(600, 100, seed=41)
    mask: StreamObject = image(600, 300, mask_raw, NameObject("/DeviceGray"))
    sharp: StreamObject = image(
        600, 300, noise_rgb(600, 300, seed=42), NameObject("/DeviceRGB"), smask=mask
    )
    wide: StreamObject = image(
        600, 300, noise_rgb(600, 300, seed=43), NameObject("/DeviceRGB"), smask=mask
    )
    original: bytes = pdf([(sharp, 1.0, 0.5), (wide, 2.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)

    first, second = images(result.data)
    assert first.raw_get("/SMask").idnum == second.raw_get("/SMask").idnum
    sizes: list[tuple[int, int]] = [
        (int(picture["/Width"]), int(picture["/Height"])) for picture in (first, second)
    ]
    assert sizes[0] != sizes[1]
    mask_after: Any = first["/SMask"].get_object()
    largest: tuple[int, int] = max(sizes, key=lambda size: size[0] * size[1])
    assert (int(mask_after["/Width"]), int(mask_after["/Height"])) == largest
    once: Any = Image.frombytes("L", (600, 300), mask_raw)
    if largest != (600, 300):
        once = once.resize(largest, Image.Resampling.LANCZOS)
    assert zlib.decompress(mask_after._data) == once.tobytes()

# pyright: reportMissingImports=false
# WHY file-level: pypdf and Pillow are the `benchmarks` extra, absent in the default (extra-less)
# install the typecheck gate runs against.
"""A PDF over the per-PDF floor has only its pictures shrunk, just enough to fit (OME-1875).

FEATURE: GDP.pdf, the first Benchmark that sends a PDF to the Candidate. 8 of its 100 PDFs are
over the floor PR 1 enforces (20,000,000 bytes of base64, 15,000,000 of file); the team decided
on 24–25 Nov to shrink just those, at the highest picture resolution that fits, and to record
the dpi per Case as a declared deviation.

INVARIANTS pinned here:
- a PDF that fits comes back byte-identical (92 of the 100 must never change);
- shrinking never touches text: every page extracts the same text before and after;
- a picture keeps its SMask (its transparency), and a picture whose re-encode would be bigger
  keeps its original bytes (never-grow);
- the same input gives the same bytes, because the result is sealed into a Case Digest;
- nothing fitting is an error, never a quietly oversized PDF.

Stand-ins: every PDF is built with pypdf by ``pdf_shrink_helpers``, a few hundred KB at most,
and the limit is lowered to match (``max_base64_bytes``), so no test holds a real 34 MB GDP.pdf
file.
"""

from __future__ import annotations

import hashlib
import io
import zlib
from typing import Any

import pytest

pytest.importorskip("pypdf")
pytest.importorskip("PIL")

pytest.importorskip("pypdfium2")

from pdf_shrink_helpers import PAGE_TEXT as _PAGE_TEXT  # noqa: E402
from pdf_shrink_helpers import b64_len as _b64_len  # noqa: E402
from pdf_shrink_helpers import image as _image  # noqa: E402
from pdf_shrink_helpers import images as _images  # noqa: E402
from pdf_shrink_helpers import noise_rgb as _noise_rgb  # noqa: E402
from pdf_shrink_helpers import pdf as _pdf  # noqa: E402
from pdf_shrink_helpers import photo_with_smask_pdf as _photo_with_smask_pdf  # noqa: E402
from pdf_shrink_helpers import soft_rgb as _soft_rgb  # noqa: E402
from pypdf import PdfReader, PdfWriter  # noqa: E402
from pypdf.generic import (  # noqa: E402
    ArrayObject,
    BooleanObject,
    ByteStringObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from screamingface_engine_inspect.pdf_placement import effective_dpi, placed_sizes  # noqa: E402
from screamingface_engine_inspect.pdf_shrink import (  # noqa: E402
    DPI_LADDER,
    QUALITY_LADDER,
    PdfShrinkError,
    ShrunkPdf,
    shrink_pdf_to_floor,
)


def test_a_pdf_that_fits_is_returned_byte_identical() -> None:
    """92 of GDP.pdf's 100 PDFs fit as published; INVARIANT: they reach the Candidate unchanged."""

    original: bytes = _photo_with_smask_pdf()

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original))

    assert result.data == original
    assert (result.mode, result.dpi, result.quality) == ("unchanged", None, None)
    assert result.original_bytes == len(original)


def test_an_oversized_pdf_shrinks_its_pictures_until_it_fits() -> None:
    """The photo is 600 dpi and the limit admits about a quarter of it: the result fits, names
    the ladder step that fit, and its picture is resampled to that step's dpi."""

    original: bytes = _photo_with_smask_pdf()
    limit: int = _b64_len(original) // 4

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=limit)

    assert _b64_len(result.data) <= limit
    assert result.mode in ("strict", "recode")
    assert result.dpi in DPI_LADDER and result.quality in QUALITY_LADDER
    picture: Any = _images(result.data)[0]
    # 1200 px across 2 inches at the step's dpi: 300 dpi → 600 px.
    assert int(picture["/Width"]) == round(1200 * result.dpi / 600)
    assert picture["/Filter"] == "/DCTDecode"


def test_shrinking_keeps_every_pages_text_and_the_pictures_smask() -> None:
    """INVARIANT: only pictures change. The text a provider extracts is the same, and the soft
    mask stays attached, resampled to the picture's new size."""

    original: bytes = _photo_with_smask_pdf()

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 4)

    before: PdfReader = PdfReader(io.BytesIO(original))
    after: PdfReader = PdfReader(io.BytesIO(result.data))
    assert len(after.pages) == len(before.pages)
    assert [p.extract_text() for p in after.pages] == [p.extract_text() for p in before.pages]
    assert _PAGE_TEXT in after.pages[0].extract_text()
    picture: Any = _images(result.data)[0]
    mask: Any = picture["/SMask"].get_object()
    assert (int(mask["/Width"]), int(mask["/Height"])) == (
        int(picture["/Width"]),
        int(picture["/Height"]),
    )


def test_a_flat_indexed_picture_keeps_its_bytes_when_jpeg_would_be_bigger() -> None:
    """Never-grow: a 4-colour palette line drawing at 400 dpi is about 1.1 KB as Flate; at
    300 dpi it would be about 53 KB as JPEG and 2 KB as Flate of RGB pixels (measured on
    Pillow 13.0.0). The noise photo beside it forces a shrink; the drawing must come out with
    the same pixels, palette and size."""

    palette: ByteStringObject = ByteStringObject(
        bytes([255, 255, 255, 0, 0, 0, 200, 0, 0, 0, 0, 200])
    )
    indexed: ArrayObject = ArrayObject(
        [NameObject("/Indexed"), NameObject("/DeviceRGB"), NumberObject(3), palette]
    )
    # One-pixel black lines every 7 px across and red ones every 9 px down, on white.
    diagram_raw: bytes = bytes(
        1 if x % 7 == 0 else 2 if y % 9 == 0 else 0 for y in range(400) for x in range(400)
    )
    diagram: StreamObject = _image(400, 400, diagram_raw, indexed)
    photo: StreamObject = _image(1200, 600, _noise_rgb(1200, 600, seed=3), NameObject("/DeviceRGB"))
    original: bytes = _pdf([(diagram, 1.0, 1.0), (photo, 2.0, 1.0)])
    diagram_before: Any = _images(original)[0]

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 3)

    diagram_after: Any = _images(result.data)[0]
    assert diagram_after["/ColorSpace"][0] == "/Indexed"
    assert int(diagram_after["/Width"]) == 400
    assert diagram_after.get_data() == diagram_before.get_data()
    photo_after: Any = _images(result.data)[1]
    assert int(photo_after["/Width"]) < 1200


def test_the_same_pdf_shrinks_to_the_same_bytes_every_time() -> None:
    """INVARIANT: the shrunk PDF is sealed into the Case Digest, so two runs must agree byte for
    byte (no timestamps, no random ids, no order that depends on the run)."""

    original: bytes = _photo_with_smask_pdf()
    limit: int = _b64_len(original) // 4

    first: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=limit)
    second: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=limit)

    assert first == second


def test_a_pdf_no_ladder_step_can_fit_raises_the_named_error() -> None:
    """Below even the 100 dpi, quality 75 step, the import must stop, never seal an oversized
    PDF the provider would refuse at run time."""

    original: bytes = _photo_with_smask_pdf()

    with pytest.raises(PdfShrinkError, match="100 dpi"):
        shrink_pdf_to_floor(original, max_base64_bytes=1_000)


def test_a_jbig2_mask_is_never_decoded_so_no_machine_needs_jbig2dec() -> None:
    """pypdf decodes JBIG2 only by running the external ``jbig2dec`` binary, which a Mac with
    Homebrew has and the Engine image does not; GDP.pdf ``cbbbf202`` (a JPEG 2000 picture with a
    JBIG2 stencil mask) shrank on macOS and failed in the image. INVARIANT: the shrink never
    decodes JBIG2, so it gives the same bytes with or without the binary.

    Stand-in: the mask's bytes are not valid JBIG2, so any attempt to decode them fails loudly.
    """

    stencil: DecodedStreamObject = DecodedStreamObject()
    stencil.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(1200),
            NameObject("/Height"): NumberObject(600),
            NameObject("/ImageMask"): BooleanObject(True),
            NameObject("/Filter"): NameObject("/JBIG2Decode"),
        }
    )
    stencil.set_data(b"not JBIG2 - decoding this must never be attempted")
    photo: StreamObject = _image(1200, 600, _noise_rgb(1200, 600, seed=5), NameObject("/DeviceRGB"))
    original: bytes = _pdf([(photo, 2.0, 1.0), (stencil, 2.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 4)

    assert _b64_len(result.data) <= _b64_len(original) // 4
    mask_after: Any = _images(result.data)[1]
    assert mask_after._data == b"not JBIG2 - decoding this must never be attempted"


def test_a_pictures_dpi_is_measured_from_where_the_page_draws_it() -> None:
    """Effective dpi = pixels ÷ placed inches, the placement read from the content stream's
    transformation matrix (cm), including a Form XObject's own /Matrix.

    600×300 px drawn at 2×1 inch is 300 dpi; the same picture inside a form scaled by 0.5 is
    drawn at 1×0.5 inch, so 600 dpi.
    """

    picture: StreamObject = _image(600, 300, bytes(600 * 300 * 3), NameObject("/DeviceRGB"))
    writer: PdfWriter = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    picture_ref = writer._add_object(picture)
    form: DecodedStreamObject = DecodedStreamObject()
    form.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([NumberObject(0), NumberObject(0)] * 2),
            NameObject("/Matrix"): ArrayObject(
                [FloatObject(0.5), NumberObject(0), NumberObject(0), FloatObject(0.5)]
                + [NumberObject(0), NumberObject(0)]
            ),
            NameObject("/Resources"): DictionaryObject(
                {NameObject("/XObject"): DictionaryObject({NameObject("/P"): picture_ref})}
            ),
        }
    )
    form.set_data(b"q 144 0 0 72 0 0 cm /P Do Q")
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject(
                {NameObject("/P"): picture_ref, NameObject("/F"): writer._add_object(form)}
            )
        }
    )
    content: DecodedStreamObject = DecodedStreamObject()
    content.set_data(b"q 144 0 0 72 0 0 cm /P Do Q /F Do")
    page[NameObject("/Contents")] = writer._add_object(content)

    sizes: dict[int, list[tuple[float, float]]] = placed_sizes(writer)

    placements: list[tuple[float, float]] = sizes[picture_ref.idnum]
    assert sorted(placements) == [(72.0, 36.0), (144.0, 72.0)]
    # The lowest dpi wins (the largest placement): 300, not 600.
    assert effective_dpi(600, 300, placements) == pytest.approx(300.0)
    assert effective_dpi(600, 300, [(72.0, 36.0)]) == pytest.approx(600.0)


def test_the_flate_stand_in_really_is_lossless_flate() -> None:
    """Guards the stand-ins: the pictures above must be stored as Flate, the way GDP.pdf's
    scanned pictures are, or the never-grow test would compare against a JPEG."""

    original: bytes = _photo_with_smask_pdf()
    picture: Any = _images(original)[0]

    assert picture["/Filter"] == "/FlateDecode"
    assert zlib.decompress(picture._data) == _noise_rgb(1200, 600, seed=7)


def test_the_first_step_that_fits_is_the_highest_dpi_then_quality_then_strict() -> None:
    """INVARIANT (the ladder's order): dpi high to low, quality 90 before 85 before 75, strict
    before recode, so a Case is never sealed blurrier than it has to be. A 600 dpi photo with
    room for half its bytes fits at the very first step; a reordered ladder would name another
    (quality 75 fits too, and so does recode)."""

    original: bytes = _photo_with_smask_pdf()

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 2)

    assert (result.dpi, result.quality, result.mode) == (300, 90, "strict")


def test_a_pdf_whose_pictures_are_all_under_the_dpi_shrinks_by_recode() -> None:
    """3 of GDP.pdf's 8 large PDFs hold no picture above 300 dpi, so resampling changes nothing
    and they fit only because recode re-encodes big pictures at their own size. A 600×300 px
    photo drawn at 2×1 inch is exactly 300 dpi: the result is recode, at the same pixel size."""

    photo: StreamObject = _image(600, 300, _soft_rgb(600, 300, seed=11), NameObject("/DeviceRGB"))
    original: bytes = _pdf([(photo, 2.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 2)

    assert (result.dpi, result.quality, result.mode) == (300, 90, "recode")
    picture: Any = _images(result.data)[0]
    assert (int(picture["/Width"]), int(picture["/Height"])) == (600, 300)
    assert picture["/Filter"] == "/DCTDecode"


def test_a_photo_with_an_icc_profile_keeps_it() -> None:
    """A picture's ICC profile says what its colour numbers mean; GDP.pdf ``778c5b52`` has 119
    such pictures. INVARIANT: a shrunk RGB photo still points at its own 3-component profile,
    never at plain DeviceRGB."""

    from PIL import ImageCms

    profile: DecodedStreamObject = DecodedStreamObject()
    profile[NameObject("/N")] = NumberObject(3)
    profile.set_data(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    icc: ArrayObject = ArrayObject([NameObject("/ICCBased"), profile])
    photo: StreamObject = _image(1200, 600, _noise_rgb(1200, 600, seed=13), icc)
    original: bytes = _pdf([(photo, 2.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 2)

    picture: Any = _images(result.data)[0]
    assert int(picture["/Width"]) < 1200
    space: Any = picture["/ColorSpace"]
    assert space[0] == "/ICCBased"
    assert int(space[1].get_object()["/N"]) == 3
    assert space[1].get_object().get_data() == profile.get_data()


def test_a_pdf_that_fits_once_duplicates_are_merged_keeps_every_picture() -> None:
    """Stage 2 comes before any picture changes: a PDF holding the same picture twice fits once
    the two copies are merged, and the result says ``lossless`` with the picture's pixels, size
    and coding as they were."""

    raw: bytes = _noise_rgb(600, 300, seed=17)
    first: StreamObject = _image(600, 300, raw, NameObject("/DeviceRGB"))
    second: StreamObject = _image(600, 300, raw, NameObject("/DeviceRGB"))
    original: bytes = _pdf([(first, 2.0, 1.0), (second, 2.0, 1.0)])

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) * 3 // 4)

    assert (result.mode, result.dpi, result.quality) == ("lossless", None, None)
    for picture in _images(result.data):
        assert (int(picture["/Width"]), picture["/Filter"]) == (600, "/FlateDecode")
        assert picture.get_data() == raw


def test_the_stand_in_pdf_shrinks_to_these_exact_bytes() -> None:
    """The shrink reaches into pypdf (``_xobj_to_image``, ``_objects``, ``_data``,
    ``decoded_self``), and a pypdf or Pillow release can change the bytes it writes without
    removing any of those names (``9aa846c0`` came out 2,144 bytes apart on pypdf 6.21.4 and
    7.2.0). INVARIANT: the shrunk bytes are sealed into a Case Digest, so a change to them must
    be seen.

    AIDEV-NOTE: this fails on any change to the shrunk bytes. If the change is meant (a pypdf or
    Pillow bump, a change to the shrink), update the hash here AND re-seal GDP.pdf, because its
    8 shrunk PDFs change too.
    """

    original: bytes = _photo_with_smask_pdf()

    result: ShrunkPdf = shrink_pdf_to_floor(original, max_base64_bytes=_b64_len(original) // 4)

    # Measured 7 Dec, the same on macOS arm64 (Python 3.12) and in the Engine's linux/amd64 image
    # (Python 3.13), pypdf 6.21.4 and Pillow 13.0.0.
    assert (
        hashlib.sha256(result.data).hexdigest()
        == "e2af419ec87dc836c7705172e450fe8c28dd41777928299644adc759494f2331"
    )

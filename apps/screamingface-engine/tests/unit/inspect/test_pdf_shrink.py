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

Stand-ins: every PDF is built here with pypdf and Pillow, a few hundred KB at most, and the
limit is lowered to match (``max_base64_bytes``), so no test holds a real 34 MB GDP.pdf file.
"""

from __future__ import annotations

import base64
import io
import random
import zlib
from typing import Any

import pytest

pytest.importorskip("pypdf")
pytest.importorskip("PIL")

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

#: Points per inch: PDF user space is 1/72 inch.
_POINTS_PER_INCH: int = 72
#: The page's one line of text, extracted before and after the shrink.
_PAGE_TEXT: str = "Annual report 2025, revenue table"


def _b64_len(data: bytes) -> int:
    """How many bytes ``data`` takes as base64 (the unit the floor is counted in)."""

    return len(base64.b64encode(data))


def _noise_rgb(width: int, height: int, seed: int) -> bytes:
    """Raw RGB bytes of seeded noise: a photo-like picture that JPEG shrinks and Flate cannot."""

    rng: random.Random = random.Random(seed)
    return bytes(rng.getrandbits(8) for _ in range(width * height * 3))


def _image(
    width: int,
    height: int,
    raw: bytes,
    colour_space: object,
    smask: StreamObject | None = None,
) -> StreamObject:
    """An image XObject stored lossless (Flate), as a PDF producer writes a scanned picture."""

    image: DecodedStreamObject = DecodedStreamObject()
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): colour_space,
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    image.set_data(raw)
    encoded: StreamObject = image.flate_encode()
    if smask is not None:
        encoded[NameObject("/SMask")] = smask
    return encoded


def _pdf(pictures: list[tuple[StreamObject, float, float]]) -> bytes:
    """A one-page Letter PDF: one line of Helvetica text, then each picture at (w, h) inches."""

    writer: PdfWriter = PdfWriter()
    page = writer.add_blank_page(width=8.5 * _POINTS_PER_INCH, height=11 * _POINTS_PER_INCH)
    font: DictionaryObject = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    xobjects: DictionaryObject = DictionaryObject()
    ops: list[str] = [f"BT /F1 12 Tf 72 740 Td ({_PAGE_TEXT}) Tj ET"]
    for index, (picture, w_in, h_in) in enumerate(pictures):
        name: str = f"/Im{index}"
        xobjects[NameObject(name)] = writer._add_object(picture)
        ops.append(
            f"q {w_in * _POINTS_PER_INCH} 0 0 {h_in * _POINTS_PER_INCH} 72 {100 + 200 * index} cm "
            f"{name} Do Q"
        )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
            NameObject("/XObject"): xobjects,
        }
    )
    content: DecodedStreamObject = DecodedStreamObject()
    content.set_data("\n".join(ops).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(content)
    buffer: io.BytesIO = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _photo_with_smask_pdf() -> bytes:
    """One 1200×600 noise photo drawn at 2×1 inch (600 dpi), with a 1200×600 soft mask."""

    mask: StreamObject = _image(1200, 600, bytes([255]) * (1200 * 600), NameObject("/DeviceGray"))
    photo: StreamObject = _image(
        1200, 600, _noise_rgb(1200, 600, seed=7), NameObject("/DeviceRGB"), smask=mask
    )
    return _pdf([(photo, 2.0, 1.0)])


def _images(pdf: bytes) -> list[Any]:
    """The page's image XObjects, in resource-name order."""

    resources: Any = PdfReader(io.BytesIO(pdf)).pages[0]["/Resources"]
    xobjects: Any = resources["/XObject"]
    return [xobjects[name].get_object() for name in sorted(xobjects)]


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

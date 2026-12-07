# pyright: reportMissingImports=false
# WHY file-level: pypdf and Pillow are the `benchmarks` extra, absent in the default (extra-less)
# install the typecheck gate runs against.
"""Stand-in PDFs for the GDP.pdf shrink's tests (OME-1875).

Every PDF is built here with pypdf, a few hundred KB at most, and each test lowers the limit to
match (``max_base64_bytes``), so no test holds a real 34 MB GDP.pdf file. Not a test module: the
``test_pdf_shrink*.py`` files import it, each after its own ``pytest.importorskip("pypdf")``.
"""

from __future__ import annotations

import base64
import io
import random
from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
)

#: Points per inch: PDF user space is 1/72 inch.
POINTS_PER_INCH: int = 72
#: The page's one line of text, extracted before and after the shrink.
PAGE_TEXT: str = "Annual report 2025, revenue table"


def b64_len(data: bytes) -> int:
    """How many bytes ``data`` takes as base64 (the unit the floor is counted in)."""

    return len(base64.b64encode(data))


def noise_rgb(width: int, height: int, seed: int) -> bytes:
    """Raw RGB bytes of seeded noise: a photo-like picture that JPEG shrinks and Flate cannot."""

    rng: random.Random = random.Random(seed)
    return bytes(rng.getrandbits(8) for _ in range(width * height * 3))


def image(
    width: int,
    height: int,
    raw: bytes,
    colour_space: object,
    smask: StreamObject | None = None,
) -> StreamObject:
    """An image XObject stored lossless (Flate), as a PDF producer writes a scanned picture."""

    picture: DecodedStreamObject = DecodedStreamObject()
    picture.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): colour_space,
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    picture.set_data(raw)
    encoded: StreamObject = picture.flate_encode()
    if smask is not None:
        encoded[NameObject("/SMask")] = smask
    return encoded


def pdf(pictures: list[tuple[StreamObject, float, float]]) -> bytes:
    """A one-page Letter PDF: one line of Helvetica text, then each picture at (w, h) inches."""

    writer: PdfWriter = PdfWriter()
    page = writer.add_blank_page(width=8.5 * POINTS_PER_INCH, height=11 * POINTS_PER_INCH)
    font: DictionaryObject = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    xobjects: DictionaryObject = DictionaryObject()
    ops: list[str] = [f"BT /F1 12 Tf 72 740 Td ({PAGE_TEXT}) Tj ET"]
    #: A stream already written, by the identity of its Python object, so that two pictures
    #: given the same mask object share one mask in the PDF.
    written: dict[int, Any] = {}
    for index, (picture, w_in, h_in) in enumerate(pictures):
        name: str = f"/Im{index}"
        _number_inner_streams(writer, picture, written)
        xobjects[NameObject(name)] = writer._add_object(picture)
        ops.append(
            f"q {w_in * POINTS_PER_INCH} 0 0 {h_in * POINTS_PER_INCH} 72 {100 + 200 * index} cm "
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


def _number_inner_streams(
    writer: PdfWriter, picture: StreamObject, written: dict[int, Any]
) -> None:
    """Give every stream a picture holds (its soft mask, its ICC profile) its own object number.

    WHY: a stream must be its own numbered object; one left inside the picture's dictionary is a
    malformed PDF, which PDFium draws without the mask and pypdf cannot clone.
    """

    def numbered(value: Any) -> Any:
        if not isinstance(value, StreamObject):
            return value
        if id(value) not in written:
            written[id(value)] = writer._add_object(value)
        return written[id(value)]

    for key in list(picture.keys()):
        value: Any = picture.raw_get(key)
        if isinstance(value, ArrayObject):
            for position, item in enumerate(value):
                value[position] = numbered(item)
        else:
            picture[NameObject(key)] = numbered(value)


def photo_with_smask_pdf() -> bytes:
    """One 1200×600 noise photo drawn at 2×1 inch (600 dpi), with a 1200×600 soft mask."""

    mask: StreamObject = image(1200, 600, bytes([255]) * (1200 * 600), NameObject("/DeviceGray"))
    photo: StreamObject = image(
        1200, 600, noise_rgb(1200, 600, seed=7), NameObject("/DeviceRGB"), smask=mask
    )
    return pdf([(photo, 2.0, 1.0)])


def images(pdf: bytes) -> list[Any]:
    """The page's image XObjects, in resource-name order."""

    resources: Any = PdfReader(io.BytesIO(pdf)).pages[0]["/Resources"]
    xobjects: Any = resources["/XObject"]
    return [xobjects[name].get_object() for name in sorted(xobjects)]


def soft_rgb(width: int, height: int, seed: int) -> bytes:
    """Raw RGB bytes of a colour gradient with a little seeded noise: like a photo, it is much
    smaller as JPEG than as Flate, and unlike pure noise its JPEG is small at every quality."""

    rng: random.Random = random.Random(seed)
    return bytes(
        max(
            0,
            min(
                255, (x * 255 // width if channel != 1 else y * 255 // height) + rng.randint(-6, 6)
            ),
        )
        for y in range(height)
        for x in range(width)
        for channel in range(3)
    )

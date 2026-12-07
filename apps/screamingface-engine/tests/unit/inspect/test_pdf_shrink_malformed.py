# pyright: reportMissingImports=false
# WHY file-level: pypdf, pypdfium2 and Pillow are the `benchmarks` extra, absent in the default
# (extra-less) install the typecheck gate runs against.
"""A damaged or hostile PDF stops the GDP.pdf shrink with its own named error (OME-1875).

FEATURE: the shrink runs at import, on PDFs downloaded from a dataset revision. A corrupted
download, or a PDF built to exhaust time or memory, must stop the import with
``PdfShrinkError``, never hang it, get it killed for memory, or end it with a library traceback
that names no Case.

INVARIANTS pinned here:
- a form that draws itself is walked once, not once per nesting level;
- unreadable bytes and an undecodable picture raise ``PdfShrinkError``;
- a Flate stream is never inflated past the picture buffer limit.
"""

from __future__ import annotations

import zlib
from typing import Any

import pytest

pytest.importorskip("pypdf")
pytest.importorskip("PIL")
pytest.importorskip("pypdfium2")

from pdf_shrink_helpers import b64_len, image, noise_rgb, pdf  # noqa: E402
from pypdf import PdfWriter  # noqa: E402
from pypdf.generic import (  # noqa: E402
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from screamingface_engine_inspect import pdf_picture_streams  # noqa: E402
from screamingface_engine_inspect.pdf_placement import image_xobjects, placed_sizes  # noqa: E402
from screamingface_engine_inspect.pdf_shrink import (  # noqa: E402
    PdfShrinkError,
    shrink_pdf_to_floor,
)


def test_a_form_that_draws_itself_is_walked_once() -> None:
    """A Form XObject is a reusable piece of page content, and a malformed one can draw itself.
    The walk used to stop only at 12 levels deep, so a form drawing itself 5 times was parsed
    about 5^13 times: the import hung with no error (4 times took 51 s). INVARIANT: a form
    already being drawn is not entered again, so the picture inside is found exactly once.
    """

    writer: PdfWriter = PdfWriter()
    page: Any = writer.add_blank_page(width=612, height=792)
    picture_ref: Any = writer._add_object(
        image(60, 30, bytes(60 * 30 * 3), NameObject("/DeviceRGB"))
    )
    form: DecodedStreamObject = DecodedStreamObject()
    form.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([NumberObject(v) for v in (0, 0, 612, 792)]),
        }
    )
    form.set_data(b"q 144 0 0 72 0 0 cm /P Do Q" + b" /F Do" * 5)
    form_ref: Any = writer._add_object(form)
    form[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject(
                {NameObject("/P"): picture_ref, NameObject("/F"): form_ref}
            )
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/XObject"): DictionaryObject({NameObject("/F"): form_ref})}
    )
    content: DecodedStreamObject = DecodedStreamObject()
    content.set_data(b"/F Do")
    page[NameObject("/Contents")] = writer._add_object(content)

    assert placed_sizes(writer) == {picture_ref.idnum: [(144.0, 72.0)]}
    assert list(image_xobjects(writer)) == [picture_ref.idnum]


def test_bytes_that_are_not_a_readable_pdf_raise_the_named_error() -> None:
    """A download cut short still starts with ``%PDF-``. INVARIANT: the shrink says so with its
    own error, the way the importer refuses an oversized PDF, instead of a pypdf traceback."""

    cut_short: bytes = b"%PDF-1.7\n" + bytes(4_000)

    with pytest.raises(PdfShrinkError, match="could not be read"):
        shrink_pdf_to_floor(cut_short, max_base64_bytes=1_000)


def test_a_picture_that_cannot_be_decoded_raises_the_named_error() -> None:
    """A picture marked as JPEG whose bytes are not one fails inside Pillow; that too must
    surface as the shrink's own error."""

    broken: StreamObject = image(1200, 600, noise_rgb(1200, 600, seed=51), NameObject("/DeviceRGB"))
    broken._data = b"not a JPEG" * 100_000
    broken[NameObject("/Filter")] = NameObject("/DCTDecode")
    original: bytes = pdf([(broken, 2.0, 1.0)])

    with pytest.raises(PdfShrinkError, match="could not be read"):
        shrink_pdf_to_floor(original, max_base64_bytes=b64_len(original) // 2)


def test_a_flate_stream_is_never_inflated_past_the_buffer_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deflate expands about 1000 to 1, so a small stream can ask for gigabytes and get the
    import killed for memory. INVARIANT: no picture stream is inflated past
    ``PICTURE_BUFFER_LIMIT``; one that would be stops the shrink by name.

    Stand-in: the limit is lowered to 100,000 bytes and the picture is 1,080,000 bytes of
    zeros, about 1 KB deflated.
    """

    monkeypatch.setattr(pdf_picture_streams, "PICTURE_BUFFER_LIMIT", 100_000)
    flat: StreamObject = image(600, 600, bytes(600 * 600 * 3), NameObject("/DeviceRGB"))
    original: bytes = pdf([(flat, 2.0, 2.0)])

    with pytest.raises(PdfShrinkError, match="inflates past 100,000 bytes"):
        shrink_pdf_to_floor(original, max_base64_bytes=1_000)


def test_inflate_gives_whole_streams_back_and_refuses_a_stream_cut_short() -> None:
    """``inflate`` stands in for ``zlib.decompress``: the same bytes for a whole stream, and the
    same ``zlib.error`` for one cut short, because the lossless step leaves a damaged stream as
    the producer wrote it and must never recompress half a picture."""

    whole: bytes = zlib.compress(b"scan line " * 1_000)

    assert pdf_picture_streams.inflate(whole) == b"scan line " * 1_000
    with pytest.raises(zlib.error):
        pdf_picture_streams.inflate(whole[: len(whole) // 2])

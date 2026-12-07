# pyright: reportMissingImports=false
# WHY file-level: this module imports pypdfium2 and Pillow (the `benchmarks` extra), absent in the
# default (extra-less) install the typecheck gate runs against.
"""Refuse a shrunk PDF whose pages no longer look like the original's (OME-1875).

FEATURE: the GDP.pdf shrink re-encodes pictures, and a picture can decode "successfully" to the
wrong pixels (inverted, tinted, its transparency lost): it is smaller, so every size check
accepts it, and it would be sealed into a Case. This module is the check that does not lean on
the shrink's own reading of the PDF format: PDFium, the renderer inside Chrome, draws every page
of both PDFs and the two drawings are compared.

Stages of :func:`refuse_pages_that_look_different`, in execution order:

    Stage 1 — the two PDFs must have the same number of pages.
    Stage 2 — per page: render both at 72 dpi (one pixel per point) and average each render over
              cells of 24 × 24 pixels (1/3 inch).
    Stage 3 — the page's difference is the largest gap between the two renders' averages in any
              cell, on any of red, green and blue (0 … 255). Over ``MAX_CELL_DIFFERENCE``:
              :class:`~screamingface_engine_inspect.pdf_picture_streams.PdfShrinkError`.

WHY cell averages and not pixel by pixel: a correct shrink changes single pixels a lot (a scan
drawn from 600 dpi and from 300 dpi differs at every text edge; GDP.pdf ``cbbbf202``'s pages
differ by 9.7 of 255 per pixel on average) but leaves a cell's average where it was, and a wrong
picture moves the average.

Worked example (measured 7 Dec, PDFium 5.13.0, macOS arm64): GDP.pdf ``778c5b52`` shrunk at
300 dpi, quality 85, has a largest cell gap of 14, the highest of the 8 real PDFs. The same
check on pictures the shrink once got wrong: a grey JPEG inside Flate with ``/Decode [1 0]``
(inverted) 171, 16-bit RGB 201, Lab 255, an Indexed picture with a colour-key mask 39. The
limit, 30, sits between 14 and 39.
"""

from __future__ import annotations

from typing import Any

import pypdfium2 as pdfium

from screamingface_engine_inspect.pdf_picture_streams import PdfShrinkError

#: The largest gap between the original's and the result's cell averages a page may have, of
#: 255. Measured 7 Dec: the 8 real GDP.pdf shrinks reach 14; the wrong pictures start at 39.
MAX_CELL_DIFFERENCE: int = 30
#: The side of one averaging cell, in rendered pixels: 24 pixels at 72 dpi is 1/3 inch.
_CELL_PIXELS: int = 24
#: The longest side a page is rendered at, in pixels. A page is drawn at one pixel per point
#: (GDP.pdf's largest is 24 × 36 inches, 2,592 pixels); a larger one is scaled down to this, so
#: a page of the format's maximum, 200 × 200 inches, cannot ask for 829 MB.
_MAX_RENDER_SIDE: int = 4_000


def refuse_pages_that_look_different(original: bytes, shrunk: bytes) -> None:
    """Render every page of both PDFs and raise if any page of ``shrunk`` looks different.

    Args:
        original: the PDF as published.
        shrunk: what the shrink made of it.

    Raises:
        PdfShrinkError: the page counts differ, a page's size differs, a cell average differs by
            more than ``MAX_CELL_DIFFERENCE``, or PDFium cannot open or draw one of the two.
    """

    from PIL import ImageChops  # WHY lazy: Pillow is the `benchmarks` extra.

    try:
        before: Any = pdfium.PdfDocument(original)
        after: Any = pdfium.PdfDocument(shrunk)
        # Stage 1 — same number of pages.
        if len(before) != len(after):
            raise PdfShrinkError(
                f"the shrunk PDF has {len(after)} pages, the original {len(before)}"
            )
        for index in range(len(before)):
            # Stage 2 — both pages as cell averages.
            first: Any = _cell_averages(before[index])
            second: Any = _cell_averages(after[index])
            if first.size != second.size:
                raise PdfShrinkError(f"page {index + 1} of the shrunk PDF changed its size")
            # Stage 3 — the largest gap in any cell, on any channel.
            gap: int = max(high for _, high in ImageChops.difference(first, second).getextrema())
            if gap > MAX_CELL_DIFFERENCE:
                raise PdfShrinkError(
                    f"page {index + 1} of the shrunk PDF looks different from the original: "
                    f"one 1/3-inch cell differs by {gap} of 255, the limit is "
                    f"{MAX_CELL_DIFFERENCE}"
                )
    except pdfium.PdfiumError as exc:
        raise PdfShrinkError(f"PDFium could not render the PDF to check the shrink: {exc}") from exc


def _cell_averages(page: Any) -> Any:
    """One page rendered at 72 dpi, as a small RGB picture with one pixel per 24 × 24 cell."""

    from PIL import Image

    width, height = page.get_size()
    scale: float = min(1.0, _MAX_RENDER_SIDE / max(width, height, 1.0))
    rendered: Any = page.render(scale=scale).to_pil().convert("RGB")
    cells: tuple[int, int] = (
        max(1, rendered.width // _CELL_PIXELS),
        max(1, rendered.height // _CELL_PIXELS),
    )
    return rendered.resize(cells, Image.Resampling.BOX)


__all__ = ["MAX_CELL_DIFFERENCE", "refuse_pages_that_look_different"]

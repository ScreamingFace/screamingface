# pyright: reportMissingImports=false
# WHY file-level: this module imports pypdf (the `benchmarks` extra), absent in the default
# (extra-less) install the typecheck gate runs against.
"""Where each picture of a PDF is drawn, and so its effective dpi (OME-1875).

FEATURE: the GDP.pdf shrink resamples a picture to a target dpi, and a picture's pixel count
alone does not give its dpi: the page decides how big it is drawn. A PDF page draws a picture
with the ``Do`` operator into the unit square of the current transformation matrix (the CTM),
which ``cm`` operators multiply into and ``q``/``Q`` save and restore. So the drawn width in
points is the length of the CTM's x axis, ``hypot(a, b)``, and the height ``hypot(c, d)``.

Stages of :func:`placed_sizes`, in execution order:

    Stage 1 — per page, run the content stream's ``q``/``Q``/``cm``/``Do`` operators from the
              identity matrix.
    Stage 2 — a ``Do`` naming an image records the CTM's (width, height) in points for that
              image object; a ``Do`` naming a Form XObject multiplies in the form's ``/Matrix``
              and runs the form's own content stream with the form's resources (Stage 1 again).

Worked example (GDP.pdf ``65993c56`` page 2, read 2 Dec): the page first applies
``0.75 0 0 -0.75 0 792 cm``, then draws its 5099×5141 px scan under
``816.96 0 0 -823.43 0 823.43 cm``. The product's axes are 612.72 × 617.57 points, so
8.51 × 8.58 inches: 5099 ÷ 8.51 = 599.2 dpi across, 5141 ÷ 8.58 = 599.4 dpi down, and
:func:`effective_dpi` returns the lower, 599.2. The flip (the minus sign) does not matter,
because a length is taken.

INVARIANT: a picture drawn at several sizes takes its largest placement, the one needing the
most pixels, so a shrink never drops pixels some page shows.
"""

from __future__ import annotations

import math
from typing import Any

from pypdf.generic import ContentStream, IndirectObject

#: One affine matrix as PDF writes it: [a b c d e f].
Matrix = list[float]

#: The identity matrix, where every page's content stream starts.
_IDENTITY: Matrix = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
#: Points per inch: PDF user space is 1/72 inch.
POINTS_PER_INCH: int = 72
#: How deep Form XObjects may nest before the walk stops; real PDFs nest two or three deep.
#: WHY not the only guard: depth alone lets a form that draws itself k times be parsed about
#: k^13 times (measured 2 Dec: k=3 took 1.85 s, k=4 took 51 s), so a form already being drawn
#: is also never entered again (the ``drawing`` argument of the walks below).
_MAX_FORM_DEPTH: int = 12


def placed_sizes(pdf: Any) -> dict[int, list[tuple[float, float]]]:
    """Every drawn image, as object number → its placements in points (width, height).

    Args:
        pdf: a ``PdfReader`` or ``PdfWriter``; its pages are walked, nothing is changed.

    Returns:
        One entry per image object that some page draws, with one (width, height) per ``Do``.
        An image that no page draws is absent.
    """

    sizes: dict[int, list[tuple[float, float]]] = {}
    for page in pdf.pages:
        resources: Any = page.get("/Resources")
        _walk(page.get_contents(), _resolved(resources), _IDENTITY, pdf, sizes, frozenset())
    return sizes


def image_xobjects(pdf: Any) -> dict[int, Any]:
    """Every image a page's resources name, as object number → the image stream.

    Includes images inside Form XObjects. Leaves out soft masks (an ``/SMask`` is reached
    through its image, never named in resources) and inline images (they live inside the
    content stream, carry no object number, and GDP.pdf's 8 large PDFs have none).
    """

    found: dict[int, Any] = {}
    for page in pdf.pages:
        _collect_images(_resolved(page.get("/Resources")), found, frozenset())
    return found


def _collect_images(resources: Any, found: dict[int, Any], drawing: frozenset[int]) -> None:
    """Add one resources dictionary's images to ``found``, descending into its forms.

    ``drawing`` holds the forms being descended into right now (see :func:`_form_key`).
    """

    if resources is None or len(drawing) > _MAX_FORM_DEPTH or "/XObject" not in resources:
        return
    xobjects: Any = _resolved(resources["/XObject"])
    for name in xobjects:
        reference: Any = xobjects.raw_get(name)
        xobject: Any = reference.get_object()
        subtype: Any = xobject.get("/Subtype")
        if subtype == "/Image" and isinstance(reference, IndirectObject):
            found[reference.idnum] = xobject
        elif subtype == "/Form":
            key: int = _form_key(reference, xobject)
            if key not in drawing:
                _collect_images(_resolved(xobject.get("/Resources")), found, drawing | {key})


def effective_dpi(width_px: int, height_px: int, placements: list[tuple[float, float]]) -> float:
    """The picture's resolution where it is drawn largest: pixels ÷ inches, the lower axis.

    Example: 600×300 px drawn at (144, 72) points is 2 × 1 inch → min(300, 300) = 300 dpi.
    A zero-size placement (a degenerate matrix) counts as infinitely sharp on that axis.
    """

    width_pt: float = max(width for width, _ in placements)
    height_pt: float = max(height for _, height in placements)
    across: float = width_px / (width_pt / POINTS_PER_INCH) if width_pt else math.inf
    down: float = height_px / (height_pt / POINTS_PER_INCH) if height_pt else math.inf
    return min(across, down)


def _walk(
    content: Any,
    resources: Any,
    ctm: Matrix,
    pdf: Any,
    sizes: dict[int, list[tuple[float, float]]],
    drawing: frozenset[int],
) -> None:
    """Stage 1 — run one content stream's graphics-state operators, recording each ``Do``.

    ``drawing`` holds the forms whose content streams are being run right now, outermost first
    in time (see :func:`_form_key`); its size is the nesting depth.
    """

    if content is None or len(drawing) > _MAX_FORM_DEPTH:
        return
    xobjects: Any = _resolved(resources.get("/XObject")) if resources is not None else None
    saved: list[Matrix] = []
    current: Matrix = list(ctm)
    for operands, operator in ContentStream(content, pdf).operations:
        if operator == b"q":
            saved.append(list(current))
        elif operator == b"Q" and saved:
            current = saved.pop()
        elif operator == b"cm":
            current = _multiply([float(value) for value in operands], current)
        elif operator == b"Do" and xobjects is not None and operands[0] in xobjects:
            _draw(xobjects.raw_get(operands[0]), resources, current, pdf, sizes, drawing)


def _draw(
    reference: Any,
    resources: Any,
    ctm: Matrix,
    pdf: Any,
    sizes: dict[int, list[tuple[float, float]]],
    drawing: frozenset[int],
) -> None:
    """Stage 2 — record an image's drawn size, or descend into a Form XObject.

    INVARIANT: a form that is already being drawn is not entered again. A form drawing itself
    can never finish in a real renderer either, so nothing a page shows is missed.
    """

    xobject: Any = reference.get_object()
    subtype: Any = xobject.get("/Subtype")
    if subtype == "/Image" and isinstance(reference, IndirectObject):
        a, b, c, d = ctm[:4]
        sizes.setdefault(reference.idnum, []).append((math.hypot(a, b), math.hypot(c, d)))
    elif subtype == "/Form":
        key: int = _form_key(reference, xobject)
        if key in drawing:
            return
        matrix: Matrix = [float(value) for value in xobject.get("/Matrix", _IDENTITY)]
        # WHY fall back to the caller's resources: PDF 1.1 forms may omit their own and inherit.
        own: Any = _resolved(xobject.get("/Resources"))
        _walk(
            xobject,
            own if own is not None else resources,
            _multiply(matrix, ctm),
            pdf,
            sizes,
            drawing | {key},
        )


def _form_key(reference: Any, form: Any) -> int:
    """What identifies one Form XObject while it is being drawn: its object number, or, for the
    rare form written directly inside a resources dictionary, the identity of the parsed object
    (negated, so it can never equal an object number)."""

    return reference.idnum if isinstance(reference, IndirectObject) else -id(form)


def _multiply(first: Matrix, then: Matrix) -> Matrix:
    """The matrix that applies ``first`` and then ``then`` (PDF's ``cm`` order: new × CTM)."""

    a, b, c, d, e, f = first
    p, q, r, s, t, u = then
    return [
        a * p + b * r,
        a * q + b * s,
        c * p + d * r,
        c * q + d * s,
        e * p + f * r + t,
        e * q + f * s + u,
    ]


def _resolved(value: Any) -> Any:
    """Follow an indirect reference, keeping ``None`` as ``None``."""

    return value.get_object() if value is not None else None


__all__ = ["POINTS_PER_INCH", "effective_dpi", "image_xobjects", "placed_sizes"]

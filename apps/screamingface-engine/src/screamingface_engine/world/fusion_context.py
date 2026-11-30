"""Read a Fusion's synthesizer context so the synthesizer sees the Case's pictures (OME-1679).

FEATURE (OME-1679): a Fusion has member models answer a Case, then a synthesizer writes the final
answer from theirs. The SDK compiles the synthesizer's context before any Case exists, as one
url4 struct, and url4 renders it at run time as JSON text::

    {"input": "<the Case input, as written>", "outputs": {"member_1": "about 42", ...}}

A reducer's signal calls read the same object with ``panel`` in place of ``outputs``. Members get
the Case's pictures as image parts; without this module the synthesizer would get them as base64
inside that text. The connector asks here only for a context that is not itself an envelope.

INVARIANT (spec F2): both reads are structural. The context is parsed as JSON and must have the
shape the combine parser reads (``combine/spec.py``); ``input`` is read as a member, and that
string goes through the shared envelope reader; no rendered text is ever scanned for pictures.
The engine learns that shape and nothing else about recipes, member names included.

FEATURE (OME-1741): a Fusion used as another Fusion's synthesizer. Its synthesizer reads
``{"input": "<the outer Fusion's context, as JSON text>", "outputs": …}``, so the reader unwraps
one layer at a time, at most ``MAX_FUSION_LAYERS``, down to the Case, and rebuilds every layer
around the shown Case. Spec: ``docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md``.

AIDEV-NOTE: today's SDK hands that synthesizer url4 struct text instead
(``{"input": "{input: '<Case>', outputs: …}", …}``); that is not a Fusion layer, so it is sent as
written, exactly as before, until the SDK half of OME-1741 ships.
"""

from __future__ import annotations

import json
from typing import Any

from screamingface_engine.benchmarks.candidate_input import (
    CandidateInputError,
    CandidateMessage,
    ContentPart,
    FilePart,
    ImagePart,
    media_placeholder,
    parse_candidate_input,
)
from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.combine.ports import loads_bounded
from screamingface_engine.combine.spec import _CONTEXT_KEYS  # pyright: ignore[reportPrivateUsage]

_INPUT_KEY = "input"
# WHY a bound: each layer is one more full JSON parse of a string that can hold megabytes, and a
# context nests only as deep as a recipe nests Fusions. Eight is far past any recipe written so
# far; the SDK refuses deeper at compile time (OME-1741 PR 2), so this refusal is the backstop.
MAX_FUSION_LAYERS = 8


def fusion_picture_messages(context: str | None) -> list[CandidateMessage] | None:
    """The synthesizer's user message for a picture Case, or ``None`` to send the text as is.

    Stage 1 — is it a Fusion context? A JSON object with no repeated key, ``input`` as text, exactly
        one of ``outputs`` and ``panel``, and no key the combine parser does not know. Anything
        else is ``None``, so its bytes are sent as written. While ``input`` is itself such an
        object (a Fusion used as a synthesizer, OME-1741), the reader steps into it, at most
        ``MAX_FUSION_LAYERS`` layers; the deepest ``input`` is the Case.
    Stage 2 — is that input a picture Case? It is read by the members' rules: a broken envelope is
        refused, and a plain prompt or a Case without pictures is ``None``, so a text-only Fusion
        keeps its exact bytes and every golden replays.
    Stage 3 — one user message: every picture and file part first, in Case order, then one text
        part. That text is the context with only ``input`` changed: the Case rebuilt with each
        picture's ``url`` (or file's ``file_data``) replaced by its placeholder, less the digest,
        numbered from 1 across the Case: placeholder ``index`` k is the k-th part sent before it.

    e.g. ``{"input": <v2 Case: question + 300 KB PNG>, "outputs": {...}}`` →
    ``[{"role": "user", "content": [<the PNG image part>, {"type": "text", "text":
    '{"input": "<the Case, PNG shown as {placeholder, index: 1, media_type, size}>", ...}'}]}]``.

    Raises:
        CandidateInputError: the Case under ``input`` breaks the envelope rules, or a picture's
            base64 does not decode; the text names the message and part. Or the context nests
            more than ``MAX_FUSION_LAYERS`` Fusions.
    """

    # Stage 1 — a Fusion context? Unwrapped layer by layer down to the Case (OME-1741).
    layers: list[dict[str, Any]] | None = _fusion_layers(context)
    if layers is None:
        return None
    case_input: str = layers[-1][_INPUT_KEY]

    # Stage 2 — a picture Case?
    try:
        messages: list[CandidateMessage] | None = parse_candidate_input(case_input)
    except CandidateInputError as exc:
        raise CandidateInputError(f"in the Fusion input, {exc}") from exc
    if messages is None or all(isinstance(message["content"], str) for message in messages):
        return None

    # Stage 3 — the pictures, then the text that shows them.
    media: list[ContentPart] = []
    shown: list[dict[str, Any]] = []
    for index, message in enumerate(messages):
        content: str | list[ContentPart] = message["content"]
        if isinstance(content, str):
            shown.append(dict(message))
            continue
        shown_parts: list[dict[str, Any]] = []
        for position, part in enumerate(content):
            if part["type"] == "text":
                shown_parts.append(dict(part))
                continue
            media.append(part)
            shown_parts.append(
                _shown_part(
                    part,
                    number=len(media),
                    where=f"in the Fusion input, message {index} part {position}",
                )
            )
        shown.append({"role": message["role"], "content": shown_parts})
    text: str = _rebuilt(layers, shown)
    return [{"role": "user", "content": [*media, {"type": "text", "text": text}]}]


def _rebuilt(layers: list[dict[str, Any]], shown: list[dict[str, Any]]) -> str:
    """The context's text with only the deepest ``input`` replaced by the shown Case."""

    # WHY compact: the envelope sits inside `input` as one string, the way the importer writes it.
    text: str = json.dumps(
        {"schema": CANDIDATE_INPUT_V2_SCHEMA, "messages": shown}, separators=(",", ":")
    )
    # WHY json.dumps with its defaults: url4 renders each Fusion struct the same way
    # (`StructNode.resolve`), so every layer reads exactly as the Fusion wrote it, the Case aside.
    for layer in reversed(layers):
        layer[_INPUT_KEY] = text
        text = json.dumps(layer)
    return text


def _fusion_layers(context: str | None) -> list[dict[str, Any]] | None:
    """The context's Fusion layers, outermost first, the last one holding the Case; ``None`` if
    the context is not a Fusion context.

    e.g. ``{"input": "{\"input\": \"<Case>\", \"outputs\": …}", "outputs": …}`` → two layers.
    An ``input`` that is not itself a Fusion layer (a Case, a prompt, url4 text, broken JSON)
    ends the unwrap there.

    Raises:
        CandidateInputError: layer ``MAX_FUSION_LAYERS`` still holds a Fusion layer.
    """

    outermost: dict[str, Any] | None = _fusion_object(context)
    if outermost is None:
        return None
    layers: list[dict[str, Any]] = [outermost]
    while (inner := _fusion_object(layers[-1][_INPUT_KEY])) is not None:
        # INVARIANT (spec step 3): refused whatever the Case holds. Past the bound the reader
        # cannot know whether a picture lies below, and base64 sent as text is what OME-1741
        # forbids.
        if len(layers) == MAX_FUSION_LAYERS:
            raise CandidateInputError(
                f"a Fusion context nests more than {MAX_FUSION_LAYERS} Fusions"
            )
        layers.append(inner)
    return layers


def _fusion_object(context: str | None) -> dict[str, Any] | None:
    """The context as a Fusion's ``{input, outputs | panel, …}`` object, or ``None`` if it is not.

    e.g. ``{"input": "…", "outputs": {…}}`` and ``{"input": "…", "panel": "…", "signals": {…}}``
    are; ``{"input": "…", "metadata": "…"}``, a repeated ``input``, or ``input`` as an object are
    not.
    """

    value: object = None
    # WHY the cheap check first: every plain prompt passes through here.
    if context and context.lstrip().startswith("{"):
        try:
            # WHY unique keys: json.loads keeps the last of two `input`s, so rebuilding the text
            # would silently drop one; no Fusion writes such a text, so it is sent as written.
            value = loads_bounded(context, unique_keys=True)
        # WHY RecursionError too: as in candidate_input.py, deep nesting is text, not a Fusion.
        except (ValueError, RecursionError):
            value = None
    # INVARIANT: the combine parser's shape rule (`parse_context`), so the two agree on what a
    # Fusion context is.
    if (
        not isinstance(value, dict)
        or not isinstance(value.get(_INPUT_KEY), str)
        or not value.keys() <= _CONTEXT_KEYS
        or ("outputs" in value) == ("panel" in value)
    ):
        return None
    return value


def _shown_part(part: ContentPart, *, number: int, where: str) -> dict[str, Any]:
    """A picture or file part with its bytes replaced by the placeholder; other fields kept."""

    if part["type"] == "image_url":
        image: dict[str, Any] = dict(part["image_url"])
        image["url"] = _shown_placeholder(part, number=number, where=where)
        return {"type": "image_url", "image_url": image}
    assert part["type"] == "file"
    file: dict[str, Any] = dict(part["file"])
    file["file_data"] = _shown_placeholder(part, number=number, where=where)
    return {"type": "file", "file": file}


def _shown_placeholder(part: ImagePart | FilePart, *, number: int, where: str) -> dict[str, Any]:
    """The placeholder as the synthesizer reads it: the shared one, numbered, less its digest.

    e.g. the second part sent → ``{"placeholder": "image", "index": 2, "media_type": "image/png",
    "size": 307200}``.
    """

    placeholder: dict[str, Any] = dict(media_placeholder(part, where=where))
    # WHY drop the digest here and only here: the synthesizer cannot hash the picture it is shown
    # beside this text, and a digest in a model's text reads as a reference to fetch, which the
    # spec's Fusion paragraph forbids. Results keep it, because a picture opened from a Case
    # Result is checked against it (OME-1271).
    del placeholder["sha256"]
    # WHY a number, and only here: the synthesizer gets every part first and this text after, so
    # it must pair part k with placeholder k. Two same-type same-size pictures look identical
    # without it. 1-based, to match MMMU's own <image 1> in its questions. Results keep the
    # Case's own layout, so they need none.
    return {"placeholder": placeholder.pop("placeholder"), "index": number, **placeholder}


__all__ = ["MAX_FUSION_LAYERS", "fusion_picture_messages"]

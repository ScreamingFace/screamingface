"""OME-1741: the Fusion layers a nested Fusion context carries.

FEATURE: image support on the benchmark path, nested Fusions. A Fusion used as another Fusion's
synthesizer reads the outer Fusion's context. Written in place, that context is url4 text that the
nested Fusion's own context quotes as a string, so its ``input`` is not JSON and the engine
cannot find the Case's pictures in it. Bound as its own struct source and read by reference, it
resolves to JSON text (``StructNode.resolve`` is ``json.dumps``), one layer per nested Fusion:

    context_1:0.0:{input: '$input', outputs: {member_1: '$model_1'}}
    /s({input: '$context_1', outputs: {member_1: '$model_2'}})

INVARIANT: only a context this compile made for a Fusion with a recipe synthesizer is bound, and
only when it reaches another Fusion as its input; every other recipe keeps its bytes (owner
decision 2026-11-30, "Yes, all nested Fusions").
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from url4 import Node, src
from url4.core.nodes import Source, StructObject

# WHY 8: the engine's Fusion reader reads at most this many layers and refuses a deeper context
# by name (spec reader rule 3, `MAX_FUSION_LAYERS` in the engine's world/fusion_context.py).
MAX_FUSION_LAYERS = 8
NESTED_TOO_DEEP = (
    f"a recipe nests more than {MAX_FUSION_LAYERS} fanout blocks inside sf.Synthesize: the SF "
    f"Engine reads at most {MAX_FUSION_LAYERS} nested layers"
)


class FusionLayers:
    """The nested Fusion contexts of one compile, and how many layers each carries."""

    def __init__(self) -> None:
        self._contexts: dict[str, int] = {}
        self._references: dict[str, int] = {}
        self._count = 0

    def layers(self, input_context: str) -> int:
        """The layers of the context a Fusion reading ``input_context`` builds; refused past 8."""

        layers = self._references.get(input_context, 0) + 1
        if layers > MAX_FUSION_LAYERS:
            raise ValueError(NESTED_TOO_DEEP)
        return layers

    def record(self, context: str, input_context: str) -> None:
        """Remember ``context``, the context a Fusion hands its recipe synthesizer."""

        self._contexts[context] = self.layers(input_context)

    def bind(self, input_context: str) -> tuple[str, Node | None]:
        """A Fusion's input: a recorded context becomes a ``context_N`` source and its reference.

        Any other input (``$input``, a stage's answer, a loop's input) is returned unchanged.
        """

        layers = self._contexts.get(input_context)
        if layers is None:
            return input_context, None
        self._count += 1
        name = f"context_{self._count}"
        reference = f"${name}"
        self._references[reference] = layers
        return reference, src(input_context, name=name, weight=0.0)


_CONTEXT_BINDING = re.compile(r"context_\d+")


def context_references(
    nodes: Iterable[Node], references: Callable[[str], list[str]]
) -> dict[str, tuple[str, ...]]:
    """What each bound ``context_N`` source references, through any context it reads in turn.

    WHY (the decoder, ``S/url4.py``): a call that reads ``$context_1`` depends on what that
    context reads, so its dependencies stay the ones the quoted url4 text gave before OME-1741.
    ``nodes`` come in source order, so a context is known before a later one reads it.
    """

    contexts: dict[str, tuple[str, ...]] = {}
    for node in nodes:
        if (
            isinstance(node, Source)
            and node.name is not None
            and _CONTEXT_BINDING.fullmatch(node.name) is not None
            and isinstance(node.value, StructObject)
        ):
            contexts[node.name] = tuple(
                dict.fromkeys(
                    name
                    for reference in references(node.value.raw)
                    for name in contexts.get(reference, (reference,))
                )
            )
    return contexts

"""OME-1741: the recipe shapes whose compiled url4 must not move when nested Fusions change.

AIDEV-NOTE: ``tests/data/ome1741_compiled_before.json`` holds what each shape compiled to on
``origin/main`` before OME-1741 (2026-11-30). Never regenerate it to make a test pass: a
difference there is a byte change in a recipe the owner said keeps its bytes.
"""

from __future__ import annotations

from collections.abc import Callable

import screamingface as sf

_PROV = ["prov/alpha", "prov/beta", "prov/gamma"]

NON_NESTED: dict[str, Callable[[], sf.Recipe]] = {
    "solo": lambda: sf.Model("prov/a"),
    "solo_prompt": lambda: sf.Model("prov/a", prompt="Answer briefly."),
    "fusion": lambda: sf.Fusion(["prov/a", "prov/b"], synthesizer="prov/s"),
    "fusion_model_prompt": lambda: sf.Fusion(
        ["prov/a", "prov/b"], synthesizer=sf.Model("prov/s", prompt="Blend.")
    ),
    "vote": lambda: sf.Fusion(_PROV, synthesizer=sf.Vote()),
    "median": lambda: sf.Fusion(_PROV, synthesizer=sf.Median(select="value")),
    "rank_then_writer": lambda: (
        sf.Fanout(_PROV) >> sf.Rank(2, by="cost_usd") >> sf.Synthesize("prov/writer")
    ),
    "chain": lambda: sf.Pipeline(["prov/a", "prov/b"]),
    "chain_into_fusion": lambda: sf.Pipeline(
        ["prov/draft", sf.Fusion(["prov/x", "prov/y"], synthesizer="prov/s")]
    ),
    "fusion_then_chain": lambda: sf.Pipeline(
        [sf.Fusion(["prov/x", "prov/y"], synthesizer="prov/s"), "prov/polish"]
    ),
    "fusion_pipeline_synthesizer": lambda: sf.Fusion(
        ["prov/a", "prov/b"], synthesizer=sf.Pipeline(["prov/j", "prov/w"])
    ),
    "fusion_as_member": lambda: sf.Fusion(
        [sf.Fusion(["prov/a", "prov/b"], synthesizer="prov/s1"), "prov/c"],
        synthesizer="prov/s2",
    ),
    "quorum": lambda: (
        sf.Fanout(["prov/a", sf.Model("prov/b", optional=True)], quorum=1)
        >> sf.Synthesize("prov/s")
    ),
}


def nested(depth: int, synthesizer: object = "prov/s") -> sf.Recipe:
    """``depth`` Fusions, each the synthesizer of the one before; the last one's is ``synthesizer``.

    Member ``i`` of layer ``i`` (outermost first) is ``prov/m<i>``.
    """

    recipe: object = synthesizer
    for index in range(depth, 0, -1):
        recipe = sf.Fusion([f"prov/m{index}"], synthesizer=recipe)  # type: ignore[arg-type]
    assert isinstance(recipe, sf.Recipe)
    return recipe


# What these nested recipes compiled to before OME-1741: their bytes are meant to change.
NESTED: dict[str, Callable[[], sf.Recipe]] = {
    "nested_2": lambda: nested(2),
    "nested_3": lambda: nested(3),
    "nested_vote": lambda: sf.Fusion(
        ["prov/a"], synthesizer=sf.Fusion(["prov/b", "prov/c"], synthesizer=sf.Vote())
    ),
}

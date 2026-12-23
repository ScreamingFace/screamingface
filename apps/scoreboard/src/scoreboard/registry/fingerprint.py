"""Composition and setup fingerprints of a run, read from its executed url4 program.

FEATURE: E30 (OME-2195) — the model registry. Spec §3.2 (what counts) and §3.3 (how it is read).

The composition is the model's identity: which models are called, how often, how their outputs
flow into each other, and which combine kind decides. The setup is everything else that changes a
result: prompts, parameters, quorum. Neither depends on names, on the provider that served a call,
on grading calls, on file fetches or on the `_sf_recipe` label.

WHY the program and not the `_sf_recipe` label: the label is attached by the Client and nothing
ties it to what the run executes (#2074 review). Here it would decide ownership.

INVARIANT: parsed with the url4 grammar only (through `classification/recipe_shape.py`, so both
read one program the same way). The one text step is `references.rename_references`.
INVARIANT: never raises. A run this cannot place has no fingerprints (None), like `recipe_shape`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from scoreboard.classification.recipe_shape import RecipeShape, candidate_program, recipe_shape
from scoreboard.registry.composition import CompositionWalk
from scoreboard.registry.setup import SetupWalk
from scoreboard.registry.walk import Scope, Tree, Unreadable, digest, sorted_trees

# AIDEV-NOTE: bump on any change to what either walk reads; the backfill recomputes every run whose
# stored version differs (spec §9).
FINGERPRINT_VERSION = 1

logger = logging.getLogger("scoreboard.registry.fingerprint")


@dataclass(frozen=True)
class Fingerprints:
    kind: RecipeShape
    # Every distinct model key the program calls, judges and checkers included, sorted.
    model_keys: tuple[str, ...]
    composition: str
    setup: str
    version: int = FINGERPRINT_VERSION


def _model_keys(tree: Tree) -> tuple[str, ...]:
    found: set[str] = set()
    pending = [tree]
    while pending:
        item = pending.pop()
        if isinstance(item, list) and item:
            if item[0] == "m":
                found.add(str(item[1]))
            pending.extend(child for child in item if isinstance(child, list))
    return tuple(sorted(found))


def _read(url4_expression: str, kind: RecipeShape) -> Fingerprints | None:
    program = candidate_program(url4_expression)
    if program is None:
        return None
    root = Scope({}, None)
    composition = ["root", sorted_trees(CompositionWalk().group(program, root, 0))]
    setup = SetupWalk().group(program, root, 0)
    keys = _model_keys(composition)
    return Fingerprints(kind, keys, digest(composition), digest(setup)) if keys else None


def fingerprints(url4_expression: str | None) -> Fingerprints | None:
    """The run's fingerprints, or None when its program cannot be read (as `recipe_shape`)."""
    kind = recipe_shape(url4_expression)
    found: Fingerprints | None = None
    if kind is not None and url4_expression is not None:
        try:
            found = _read(url4_expression, kind)
        except Unreadable as reason:
            logger.info("fingerprint: run not placeable (%s)", reason)
        except Exception as error:  # noqa: BLE001 - fail closed, never crash a submit or backfill
            # WHY the type only: a traceback could quote the stored url4, a researcher's prompt.
            logger.warning("fingerprint: reading a url4 raised %s", type(error).__name__)
    return found

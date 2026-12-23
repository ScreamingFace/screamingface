"""Model name rules: which new names are allowed, and when two names count as the same.

FEATURE: E30 (OME-2195) — the model registry. Spec §5.1, and §4.2 for `name_key`.

The rules apply to new models and renames only. Names that exist before E30 are kept as they are
(spec §5.2), so nothing here runs over stored names except `name_key`.

INVARIANT: character checks compare single characters against a fixed set. No pattern matching.
"""

from __future__ import annotations

import string
from dataclasses import dataclass
from typing import Literal

MAX_NAME_LENGTH = 40

# WHY: Irina's draft policy: letters, digits, spaces, `-` and `.` (2026-12-22 decision Q26 kept it
# without `_`). ASCII letters only: lookalike Unicode letters would defeat the uniqueness key.
ALLOWED_CHARACTERS: frozenset[str] = frozenset(string.ascii_letters + string.digits + " -.")

# WHY: `_`, `-` and space read as one separator for uniqueness, so `open_trio`, `open-trio` and
# `Open Trio` are one name. `_` is still in stored legacy names, hence it is folded too.
_SEPARATORS = str.maketrans({"_": " ", "-": " "})

type NameProblemCode = Literal["empty", "too_long", "invalid_character"]


@dataclass(frozen=True)
class NameProblem:
    code: NameProblemCode
    characters: tuple[str, ...] = ()
    # The name with `_` written as `-`, when `_` is the only problem. Shown in the error.
    suggestion: str | None = None


def name_key(name: str) -> str:
    """The key two names are compared by: case, separators and extra spaces ignored."""
    return " ".join(name.lower().translate(_SEPARATORS).split())


def check_new_name(name: str) -> NameProblem | None:
    """The reason `name` cannot be a new model name, or None when it can."""
    stripped = name.strip()
    bad = tuple(dict.fromkeys(char for char in stripped if char not in ALLOWED_CHARACTERS))
    problem: NameProblem | None = None
    if not stripped:
        problem = NameProblem("empty")
    elif len(stripped) > MAX_NAME_LENGTH:
        problem = NameProblem("too_long")
    elif bad:
        suggestion = stripped.replace("_", "-") if bad == ("_",) else None
        problem = NameProblem("invalid_character", characters=bad, suggestion=suggestion)
    return problem

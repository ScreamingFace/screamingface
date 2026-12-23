"""Rewrite the `$name` references in one url4 text, the way url4 itself reads them.

FEATURE: E30 (OME-2195) — the setup fingerprint drops binding names (spec §3.2): each `$name` is
replaced by a digest of what it names, so `member_1` and `first` read the same.

WHY url4's own reference pattern: url4 1.4.1, the version this app pins, exposes only
`find_references` (names, no positions) and `substitute_env_vars` (which turns `$name.path` into
"" when the value is not JSON, losing the path). url4 2.0's `_scan` takes a lookup, but 2.0 is not
on PyPI. `_ENV_VAR_RE` is the one pattern the url4 DAG compiler finds references with, identical
in 1.4.1 and 2.0; reusing it means this module defines no pattern of its own.
AIDEV-NOTE: when the app moves to a url4 that exposes a lookup-based scan publicly, call that
instead and delete this module. `tests/unit/registry/test_references.py` pins the behaviour.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from url4.core.ensemble import _ENV_VAR_RE

# (base name, field-path suffix) -> replacement text, or None to keep the reference as written.
type Lookup = Callable[[str, str], str | None]


def rename_references(text: str, lookup: Lookup) -> str:
    """`text` with every `$name[.path]` that `lookup` resolves replaced; `$$` kept as written."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        replacement = None if name is None else lookup(name, match.group(2))
        return match.group(0) if replacement is None else replacement

    return _ENV_VAR_RE.sub(replace, text)

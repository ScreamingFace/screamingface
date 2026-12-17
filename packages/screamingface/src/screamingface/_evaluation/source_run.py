"""The checks of a run whose Candidate reads a SyftHub source (spec D16.5, D16.6; plan PD41).

FEATURE: SyftHub sources in sf.evaluate (docs/spec/2026-12-03-syfthub-search-route.md, D16). A
source needs the caller's token, and the Engine keeps no frozen copy of a source call. Each
evaluate path calls these checks after the compile and before the capability read, so a run that
cannot work is refused before a request that spends.

INVARIANT: no text of this module holds a part of a token.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from screamingface._evaluation.model import Candidate

SOURCE_TOKEN_NEEDED: Final = (
    "a call that reads a SyftHub source needs your SyftHub token: call "
    'sf.connect("syfthub", api_key=...) (or client.connect("syfthub", api_key=...)) first. '
    "A new client, also the client of sf.configure, has no token"
)
SOURCE_NO_CAPTURE: Final = (
    "capture=True cannot be combined with a sf.DataSource: the SF Engine keeps no frozen copy "
    "of a source call"
)
SOURCE_NO_REPLAY: Final = (
    "a run with a sf.DataSource cannot be replayed from a frozen copy: the SF Engine keeps no "
    "frozen copy of a source call"
)


def has_source(candidate: Candidate) -> bool:
    """Whether the compiled Candidate reads a SyftHub source: an operation of the kind ``source``
    (PD34). WHY the operations: the compile and the url4 decode both write them, so one rule
    serves a Recipe and a linked URL4. The chat path reads the URL4 text instead
    (`_inference/source_route.py`, PD59)."""

    return any(operation.kind == "source" for operation in candidate.operations)


def check_source_run(
    candidates: Iterable[Candidate], *, source_auth: str | None, capture: bool, replay: bool = False
) -> bool:
    """Refuse a run with a source that cannot work; give whether a Candidate has a source.

    Order (PD41 steps 3 and 4): a replay from a frozen copy (D16.6), no SyftHub connection
    (D16.5, D17.1), then
    ``capture=True`` (D16.6). A run with no source passes, whatever its options.

    Raises:
        ValueError: a Candidate has a source and the run cannot work.
    """

    if not any(has_source(candidate) for candidate in candidates):
        return False
    if replay:
        raise ValueError(SOURCE_NO_REPLAY)
    if source_auth is None:
        raise ValueError(SOURCE_TOKEN_NEEDED)
    if capture:
        raise ValueError(SOURCE_NO_CAPTURE)
    return True


def sent_source_auth(
    candidates: Iterable[Candidate], *, source_auth: str | None, capture: bool, replay: bool = False
) -> str | None:
    """The token that the run sends: ``source_auth`` for a run with a source, else None.

    FEATURE (SyftHub route, PD59): the header goes only on a run that can read a source. This is
    `check_source_run` and that rule together, so no evaluate path can do one without the other.
    A result that is not None also says that a Candidate has a source, because a source run with
    no token is refused.

    Raises:
        ValueError: a Candidate has a source and the run cannot work (`check_source_run`).
    """

    checked = check_source_run(candidates, source_auth=source_auth, capture=capture, replay=replay)
    return source_auth if checked else None


__all__ = [
    "SOURCE_NO_CAPTURE",
    "SOURCE_NO_REPLAY",
    "SOURCE_TOKEN_NEEDED",
    "check_source_run",
    "has_source",
    "sent_source_auth",
]

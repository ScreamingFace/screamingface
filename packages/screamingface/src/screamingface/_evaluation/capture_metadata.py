"""The capture summary and the replay attestation of an inline sf.Router call (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). STORY: as a researcher, the copy that
``capture=True`` reports is one I can pass to ``pinned_cache=``, and a replayed answer is one the
Engine vouched for.

The Engine writes one run summary log on the call's events. A capture run states the copy it
opened (``capture.frozen_copy_id``, absent when opening it failed), ``capture.status`` and one
positive count per partial reason (``capture.partial.<reason>``, zeros omitted). A replay run
states only ``capture.replay``: the copy it replayed, which is the proof it honoured the header.

INVARIANT: capture metadata is all valid or none of it is kept: a malformed summary is never
normalized or partly salvaged.
INVARIANT: an advisory warning never replaces the outcome, whatever the warning filter says.
INVARIANT: a replay is certified only by an attestation naming exactly the requested copy.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from screamingface._environment import SDK_PACKAGE_ROOT
from screamingface.errors import ExecutionError
from screamingface.warnings import EvaluationWarning

#: A copy id as the Engine writes it: a lowercase canonical UUID.
CANONICAL_UUID = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
#: The Engine's partial reasons, as its capture tally names them.
REASONS = frozenset({"ambiguous", "error", "failed", "local", "missing", "open", "refused", "seal"})
PREFIX = "capture."
_COPY = "capture.frozen_copy_id"
_STATUS = "capture.status"
_REPLAY = "capture.replay"
_PARTIAL = "capture.partial."
MISSING_WARNING = (
    "the Engine did not confirm capture for this sf.Router call; the Router outcome is "
    "preserved, but it cannot be assumed reproducible"
)
MALFORMED_WARNING = (
    "the Engine returned malformed capture metadata for this sf.Router call; the Router outcome "
    "is preserved, but capture is not certified"
)


@dataclass(frozen=True)
class CaptureFields:
    """The three public capture fields of `sf.RouterAnswer` and `RouterExecutionError`."""

    pinned_cache: str | None = None
    capture_status: Literal["complete", "partial"] | None = None
    capture_partial_reasons: tuple[str, ...] = ()


NO_CAPTURE = CaptureFields()


def captured(summary: Mapping[str, object] | None) -> CaptureFields:
    """What a capture call reports; a missing or malformed summary clears every field and warns
    once, and never raises."""

    if summary is None:
        _advise(MISSING_WARNING)
        return NO_CAPTURE
    found = _valid(summary)
    if found is None:
        _advise(MALFORMED_WARNING)
        return NO_CAPTURE
    return found


def replayed(summary: Mapping[str, object] | None, requested: str) -> CaptureFields:
    """The echo of a replay the Engine attested; raises ``replay_unsupported`` otherwise."""

    # WHY exactly one key: a replay run states only the copy it replayed; anything else is not
    # the attestation the Engine writes, so the answer may have run live.
    if summary is None or dict(summary) != {_REPLAY: requested}:
        raise ExecutionError(
            "The SF Engine did not confirm that this sf.Router call replayed the pinned cache, so "
            "its answer is not returned; it may have run live and been billed",
            code="replay_unsupported",
            permanent=True,
        )
    return CaptureFields(pinned_cache=requested)


def _valid(summary: Mapping[str, object]) -> CaptureFields | None:
    """The fields of a summary whose values all agree, or None when it is malformed."""

    reasons = _reasons(summary)
    copy = summary.get(_COPY)
    opened = copy if isinstance(copy, str) and CANONICAL_UUID.match(copy) else None
    if reasons is None or (_COPY in summary and opened is None):
        return None
    status = summary.get(_STATUS)
    if status == "complete" and opened is not None and not reasons:
        return CaptureFields(opened, "complete", ())
    partial = status == "partial" and bool(reasons)
    return CaptureFields(opened, "partial", tuple(sorted(reasons))) if partial else None


def _reasons(summary: Mapping[str, object]) -> list[str] | None:
    """The summary's partial reasons, or None when a key or a count is not one."""

    reasons: list[str] = []
    for key, count in summary.items():
        if key in (_COPY, _STATUS):
            continue
        reason = key.removeprefix(_PARTIAL)
        # WHY `type(...) is int`: a bool is an int in Python, and neither it nor a float nor a
        # numeric string is a count.
        if reason == key or reason not in REASONS or type(count) is not int or count < 1:
            return None
        reasons.append(reason)
    return reasons


def _advise(text: str) -> None:
    # INVARIANT: a filter that promotes this category to an error must not replace
    # the paid outcome, so the promoted warning is swallowed here.
    try:
        warnings.warn(text, EvaluationWarning, skip_file_prefixes=(SDK_PACKAGE_ROOT,))
    except EvaluationWarning:
        pass


__all__ = [
    "CANONICAL_UUID",
    "MALFORMED_WARNING",
    "MISSING_WARNING",
    "NO_CAPTURE",
    "PREFIX",
    "CaptureFields",
    "captured",
    "replayed",
]

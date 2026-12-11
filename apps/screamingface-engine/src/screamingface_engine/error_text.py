"""The engine's ONE policy for error text that crosses a public boundary.

Two boundaries publish a failed run's diagnosis to someone outside the engine: the benchmark
result contract (`benchmarks/aggregation.py::public_error`) and the transactional HTTP problem
body (`rest/routes.py::_terminal_response`). Both face the same hazard — the `message` on a
terminal error is `str(exc)` of whatever exception ended the run, which for any provider-facing
adapter is the provider's own text: a response body, a refusal, an auth error quoting the key
that failed. A second, divergent copy of the screen is how one of those boundaries quietly stops
matching the other, so there is one copy, here, and it is a shared leaf both halves may import.

Two tools, with different jobs:

- :func:`public_message` bounds and screens a message. It cannot tell who wrote the text; it
  caps it, flattens it to one line, and withholds it entirely when it looks like an internal
  path, a traceback, or a credential.
- :data:`ENGINE_ERROR_CODES` is the closed set of error codes the engine RESERVES to itself.
  A boundary may treat one of these as evidence that url4 core or the engine's own control plane
  authored the accompanying message — and, precisely because a boundary may, no code lifted off
  an upstream response is allowed to be one of them (`world/gateway_transport.py::_raise_for_status`
  enforces that end).
"""

from __future__ import annotations

import re

__all__ = [
    "CONTROL_PLANE_TERMINAL_CODES",
    "ENGINE_ERROR_CODES",
    "ENGINE_RESERVED_CODES",
    "PUBLIC_UNVOUCHED_CODES",
    "ROUTER_CODES",
    "ROUTING_CODES",
    "public_identifier",
    "public_message",
]

# Codes whose message is authored by url4 core or the engine's own control plane ABOUT THE
# CALLER'S OWN EXPRESSION or the engine's own limits, and whose raise sites interpolate no value
# that can have come from a remote source.
#
# INVARIANT: membership requires auditing every raise site of the code AND every class carrying
# it as a default. A CODE IS NOT AN AUTHOR — see the two ways that premise broke below. Adding a
# code also forbids an upstream from ever reporting it
# (`world/gateway_transport.py::_raise_for_status` enforces that end).
#
# Audited 2026-09-17 (OME-941 round 3). REMOVED, each with the raise site that disproved it:
#
#   - `malformed_source`       class default of BOTH `ParseError` (genuinely the caller's
#                              expression) AND `CollectionError`, whose io/layer.py sites embed
#                              the FETCHED BODY: `f"...not an iterable collection: {body[:80]!r}"`
#                              (layer.py:206) and `f"invalid NDJSON line: {line[:80]!r}"` (:243).
#                              One code, two authors — no allowlist entry can be right for it.
#   - `unknown_processor`      dag/processor.py:96 embeds `{resolved!r}`, which is
#                              `(await spawn(value)).strip()` — a MODEL OUTPUT.
#   - `unrenderable`           core/render.py:112 embeds `{text!r}`, the rendered form of an AST
#                              that may carry a fetched value.
#   - `expansion_not_iterable` dag/nodes.py:570 embeds `{exc}` of the CollectionError above.
#
# Deliberately absent from the start:
#   - `resolution_failed`  the I/O layer, and `ResolutionError`'s class default; its message can
#                          embed a remote response or a fetched URL.
#   - `internal_error`     `str()` of an arbitrary exception, by definition unvouched.
#   - `aigateway_*`, `provider_refusal`, `model_*`, `judge_*`, `*_grading_failed`, … — every
#                          provider-adjacent code in the executor and the benchmark adapters.
ENGINE_ERROR_CODES: frozenset[str] = frozenset(
    {
        # ScopeError — names a `$name`/`$N` from the caller's own expression.
        "unbound_reference",
        # CycleError — graph shape only.
        "cycle_detected",
        # io/static.py, peer/server.py — `{identity!r}`, `{node.name!r}`, both caller-supplied.
        "unknown_identity",
        # dag/nodes.py:548 — a duration and a literal, no values.
        "timeout",
        # runner/executor.py::_RunState.build_result and (OME-1835) artifacts/spool.py::
        # ResultTooLarge, raised by benchmarks/grading_endpoints.py::deliver_result. Both use
        # artifacts/delivery.py::result_too_large_message — two byte counts, no values.
        "result_too_large",
        # world/gateway_transport.py::_replay_refusal, world/router_replay_manifest.py::
        # check_replay_manifest, world/web_tools.py::FrozenToolResults.lookup (OME-1307) — a replay
        # the frozen copy cannot answer. Each raise site uses a fixed message
        # and interpolates nothing, and `_raise_for_status` never lifts the text of the upstream
        # response that triggered it.
        # AIDEV-NOTE: OME-1947 — the gateway's 410 `frozen_copy_expired` leaves the engine as
        # `frozen_copy_unavailable` with a second fixed text, capture_outcomes.REPLAY_EXPIRED_TEXT.
        # The gateway code is never an engine code, so it is not in this set.
        "frozen_copy_miss",
        "frozen_copy_unavailable",
        # world/gateway_transport.py::_raise_for_status via
        # benchmarks/failure_classes.py::logprobs_unsupported (E4b part 3) — a member call refused
        # for its logprobs. One fixed message, nothing interpolated, never the upstream text.
        "logprobs_unsupported",
        # world/branch.py JOIN via benchmarks/failure_classes.py::fail_closed (E4c) — a guard took
        # the sf.Gate word "fail_closed". One fixed message plus the gate id, never input text.
        "fail_closed",
        # combine/endpoint.py::_check_floor via combine/ports.py::QuorumNotMet (E4c skip members) —
        # member counts only, never a member text.
        "quorum_not_met",
        # world/branch.py DECIDE via benchmarks/failure_classes.py::signal_missing (E4c) — a
        # recipe-otherwise Gate read a missing number. One fixed message plus the gate id.
        "signal_missing",
        # world/refused_key_stop.py (OME-1989) — a run stopped because the provider refuses the
        # key. Fixed messages plus the Engine's own model id and a count, never the gateway's
        # code or text.
        "provider_key_refused",
        # world/chat_turn.py (chat_input_unavailable, chat_input_invalid) and world/chat_final.py
        # (final_step_ambiguous, unit U6) of POST /v1/chat/completions — each raise site uses a
        # fixed message and interpolates no value, never the input or a provider text.
        "chat_input_unavailable",
        "chat_input_invalid",
        "final_step_ambiguous",
        # world/syfthub_source.py (the /syfthub route) — each raise site uses a fixed message plus
        # the caller's own source id (checked against the owner/slug pattern) or an SDK reason
        # word. Every SDK error is replaced, so no Hub text, Space text or token is in a message.
        # tests/unit/test_syfthub_route.py pins this set to the route's own constants.
        # world/refused_key_stop.py also ends a run with syfthub_credential_missing or
        # syfthub_credential_refused and a fixed message (plan PD29).
        "syfthub_request_invalid",
        "syfthub_frozen_copy_unsupported",
        "syfthub_unconfigured",
        "syfthub_credential_missing",
        "syfthub_credential_refused",
        "syfthub_source_unavailable",
        "syfthub_unavailable",
    }
)

CONTROL_PLANE_TERMINAL_CODES: frozenset[str] = frozenset(
    {"cancelled", "queue_expired", "worker_lost", "deadline_exceeded", "spawn_failed"}
)
"""Terminal codes the engine's control plane (supervisor, warm pool, queue runner) ends a run with.

The CODE is public: each is an engine-authored constant naming why the run ended, and reporting a
cancelled, expired or lost run as ``internal_error`` mislabels a real terminal reason as an engine
fault. The MESSAGE is not: ``spawn_failed`` carries ``str(exc)``. Disjoint from
:data:`ENGINE_ERROR_CODES`, which vouches for the message too. Pinned to the raisers' own
constants by ``test_the_control_plane_set_is_exactly_the_supervisors_own_constants``.
"""

ROUTING_CODES: frozenset[str] = frozenset(
    {
        "routing_unsupported",
        "routing_profile_not_found",
        "routing_connection_missing",
        "routing_preflight_unavailable",
        "routing_preflight_failed",
        "routing_profile_mismatch",
        "routing_invalid_scores",
        "routing_ambiguous",
    }
)
"""The routed answer's codes (OME-1822, ``world/routing.py::ROUTING_STATUS``).

The CODE is the Engine's verdict on a routed answer, and a caller acts on it: the SDK reads
``routing_preflight_unavailable`` as "no model ran, asking again is safe". An upstream body that
carried one could make a failure after the classifier or the branch was sent claim that nothing
ran. The MESSAGE is not vouched for: disjoint from :data:`ENGINE_ERROR_CODES`. Pinned to the
routing table by ``tests/unit/test_routing_relayed_errors.py``.
"""

ROUTER_CODES: frozenset[str] = frozenset(
    {"router_definition_invalid", "router_unsupported", "router_evidence_invalid"}
)
"""The Router's own codes (Unit 5.2, contracts C11): two at ADMIT, one at DECIDE, all permanent.

The CODE says a Router occurrence was refused before its model I/O, or its evidence was. A
branch or classifier failure that could borrow one would claim that after a provider may have
spent. The MESSAGE is not vouched for: disjoint from :data:`ENGINE_ERROR_CODES`, so a terminal
run boundary reports one as ``internal_error`` and a record carries the phase. Pinned to the
minting modules by ``tests/unit/test_router_codes.py``.
"""

ENGINE_RESERVED_CODES: frozenset[str] = (
    ENGINE_ERROR_CODES | CONTROL_PLANE_TERMINAL_CODES | ROUTING_CODES | ROUTER_CODES
)
"""Every code a public boundary reads as engine-authored. No upstream may mint one of these
(``world/gateway_transport.py::_raise_for_status``), or it could borrow the engine's voice."""

PUBLIC_UNVOUCHED_CODES: frozenset[str] = frozenset({"intent_error"})
"""Codes a public boundary reports AS THEMSELVES while withholding their message.

``intent_error`` is how a run ends when the caller asked for something the target cannot do —
most visibly a gateway refusal of an image or PDF part for a text-only model, raised before any
provider call. Reported as ``internal_error`` it reads as an engine fault, so a sync caller cannot
tell "this model can't read your file" from a crash.

Unlike :data:`ENGINE_ERROR_CODES` the code vouches for NOTHING: ``world/connector.py`` mints it from
the gateway's 422 body (``intent_error_for``), so its message is upstream text and never crosses.
Precisely because an upstream may produce it, it is NOT in :data:`ENGINE_RESERVED_CODES` — reserving
it would forbid that mapping. Disjoint from both other sets: a code has one policy, not two.
"""


def public_identifier(value: object) -> str | None:
    """Return ``value`` if it is a short, plain identifier, else ``None``."""
    if not isinstance(value, str):
        return None
    normalized = value.strip()[:80]
    return normalized if re.fullmatch(r"[A-Za-z0-9_.:-]+", normalized) else None


def public_message(value: object, *, default: str) -> str:
    """Return a bounded, one-line ``value``, or ``default`` when it must be withheld."""
    if not isinstance(value, str) or not value.strip():
        return default
    normalized = " ".join(value.split())[:200]
    lowered = normalized.casefold()
    internal_markers = (
        "traceback (most recent call last)",
        'file "',
        "/users/",
        "/private/",
        "/tmp/",
        "/var/",
        "/home/",
    )
    return (
        default
        if any(marker in lowered for marker in internal_markers)
        or any(pattern.search(normalized) for pattern in _SENSITIVE_ERROR_PATTERNS)
        else normalized
    )


_SENSITIVE_ERROR_PATTERNS = (
    # Absolute/relative POSIX, drive-letter Windows, and UNC paths. Public
    # diagnostics retain the bounded default instead of trying to redact an
    # unbounded path grammar piecemeal.
    re.compile(r"(?i)(?:^|[\s'\"(])(?:/|\.{1,2}/)[^\s'\")]+"),
    re.compile(r"(?i)(?:^|[\s'\"(])[a-z]:\\[^\s'\")]+"),
    re.compile(r"(?i)(?:^|[\s'\"(])\\\\[^\\\s]+\\[^\s'\")]+"),
    re.compile(
        r"(?i)(?:^|[^A-Za-z0-9])(?:[A-Za-z0-9]+[_-])*"
        r"(?:authorization|password|passwd|pwd|secret|token|cookie|api[_-]?key|"
        r"access[_-]?key)\s*[:=]"
    ),
    re.compile(r"(?i)\bbearer\s+\S+"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)

"""Validate URL4 model-call parameters and apply an active retrieval ceiling.

INVARIANT: a nested call may narrow its active retrieval policy, but it cannot enable retrieval
or remove excluded domains forbidden by its parent invocation.

FEATURE (OME-1289 E4a): ``binding`` is an attribution-only param. The SDK sends
``("binding", "judge_N")`` or ``("binding", "writer_N")`` on a judge or writer call, so attribution
(a fingerprint of path plus sorted params) tells it apart from a member on the same model route.
WHY it is stripped here: the connector records the request params as they were written, and then
``model_params`` drops the interpreted params, so the gateway never sees ``binding``.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from screamingface_engine.retrieval_policy import RetrievalPolicy, normalize_excluded_domains
from screamingface_engine.router_vocabulary import strict_json
from screamingface_engine.world.config import ModelSpec
from screamingface_engine.world.errors import RunnerRequestError

WEB_SEARCH_PARAM = "web_search"
WEB_SEARCH_EXCLUDE_PARAM = "web_search_exclude"
OPERATION_BINDING_PARAM = "binding"
_INTERPRETED_PARAMS = frozenset(
    {WEB_SEARCH_PARAM, WEB_SEARCH_EXCLUDE_PARAM, OPERATION_BINDING_PARAM}
)
_RUNNER_OWNED_FIELDS = frozenset(
    {"model", "messages", "tools", "tool_choice", "stream", "web_search_excluded_domains"}
)


def apply_retrieval_policy(
    params: Mapping[str, str],
    policy: RetrievalPolicy | None,
) -> dict[str, str]:
    """Apply the active Benchmark ceiling while allowing a nested call to narrow it."""
    selected = dict(params)
    if policy is None:
        return selected
    if not policy.web_search:
        selected[WEB_SEARCH_PARAM] = "false"
        selected.pop(WEB_SEARCH_EXCLUDE_PARAM, None)
        return selected
    if selected.get(WEB_SEARCH_PARAM) != "false":
        selected[WEB_SEARCH_PARAM] = "true"
        excluded = {*policy.excluded_domains, *caller_exclusions(selected)}
        if excluded:
            selected[WEB_SEARCH_EXCLUDE_PARAM] = ":".join(sorted(excluded))
    return selected


def wants_web_search(params: Mapping[str, str], spec: ModelSpec) -> bool:
    """Resolve an optional URL4 search toggle against the declared route capabilities."""
    declared = spec.web_search
    raw = params.get(WEB_SEARCH_PARAM)
    if raw is None:
        return declared
    if raw not in {"true", "false"}:
        raise RunnerRequestError(
            "web_search must be true or false",
            code="web_retrieval_invalid",
            permanent=True,
        )
    wanted = raw == "true"
    if wanted and not declared:
        raise RunnerRequestError(
            f"web_search=true but route /{spec.id} declares web_search = false",
            code="web_retrieval_unavailable",
            permanent=True,
        )
    return wanted


def caller_exclusions(params: Mapping[str, str]) -> tuple[str, ...]:
    """Decode and normalize the URL4 form of the caller's exclusion list."""
    raw = params.get(WEB_SEARCH_EXCLUDE_PARAM)
    if not raw:
        return ()
    try:
        return normalize_excluded_domains(raw.split(":"))
    except ValueError as exc:
        raise RunnerRequestError(
            "web_search_exclude must be a colon-separated list of bare domains",
            code="web_retrieval_invalid",
            permanent=True,
        ) from exc


ANSWER_SEED_PARAM = "seed"
"""The wire name of the sampling seed — the same param the draco judge already stamps per pass,
and a standard aigateway parameter (OME-585), so discovery/preflight admit it unchanged."""


def apply_answer_seed(params: Mapping[str, str], answer_seed: str | None) -> Mapping[str, str]:
    """Stamp the run's declared answer seed onto one model call's params, if it declared one.

    FEATURE: answer seeds (OME-1038) — N seeded runs are N labelled samples, so a score can
    be published as mean ± CI and any sitting replayed.

    INVARIANT: ``None`` is a NO-OP that returns ``params`` itself, not a copy — a run that
    declared nothing must produce byte-identical egress to today's, which is what keeps every
    request-keyed replay fixture valid.

    INVARIANT: a call that states its own ``seed`` always wins. The draco judge pins one
    stable seed per pass for independent cache slots; an ambient seed overwriting those would
    silently re-key the judge cache and change grading identity.
    """
    if answer_seed is None or ANSWER_SEED_PARAM in params:
        return params
    return {**params, ANSWER_SEED_PARAM: answer_seed}


_DERIVED_SEED_BITS = 31
"""A derived seed fits a signed 32-bit integer, the narrowest range a provider's seed takes."""


@dataclass(frozen=True, slots=True)
class AttemptEgress:
    """What keeps Attempt 2 and later from being a copy of Attempt 1 (OME-1458).

    ``answer_seed`` is the seed to stamp (the run's own for Attempt 1, a derived one for a
    seeded Attempt 2+); ``cache_attempt`` is the Attempt number for the gateway's cache
    control, set only when no derived seed already gives the Attempt its own cache entry.
    """

    answer_seed: str | None
    cache_attempt: int | None


def derive_attempt_seed(answer_seed: str, attempt: int) -> str:
    """The seed Attempt ``attempt`` sends in a run seeded ``answer_seed``.

    Deterministic, so a rerun derives the same seed and is served the same stored reply, and
    different per Attempt, so a provider that honours seeds gives each Attempt its own sample.
    Worked example: run seed "7" → Attempt 2 sends the first 31 bits of sha256("7:attempt:2").
    WHY a hash, not ``seed + attempt``: run 7's Attempt 2 and run 8's Attempt 1 would collide.
    """

    digest: bytes = hashlib.sha256(f"{answer_seed}:attempt:{attempt}".encode()).digest()
    return str(int.from_bytes(digest[:4], "big") >> (32 - _DERIVED_SEED_BITS))


def attempt_egress(
    params: Mapping[str, str], answer_seed: str | None, attempt: int | None
) -> AttemptEgress:
    """Decide how one model call of Attempt ``attempt`` differs from Attempt 1's.

    Stage 1 — Attempt 1 (``attempt`` is None): nothing changes; the run's seed, if any.
    Stage 2 — the run's seed applies to this call (declared, and the call pins none of its
        own): a seed derived from it, which is its own cache entry on the gateway.
    Stage 3 — otherwise (an unseeded run, or a call pinning its own seed, which would send
        Attempt 2 the same seed): the Attempt number in the gateway's cache control.

    INVARIANT: Attempt 1's egress is byte-identical to a run without Attempts.
    """

    # Stage 1 — Attempt 1 is the ordinary call.
    if attempt is None:
        return AttemptEgress(answer_seed=answer_seed, cache_attempt=None)
    # Stage 2 — a seeded call: a seed of its own keys its own entry.
    if answer_seed is not None and ANSWER_SEED_PARAM not in params:
        return AttemptEgress(
            answer_seed=derive_attempt_seed(answer_seed, attempt), cache_attempt=None
        )
    # Stage 3 — no seed of the run's applies: name the Attempt to the cache instead.
    return AttemptEgress(answer_seed=answer_seed, cache_attempt=attempt)


RESPONSE_FORMAT_B64_PARAM = "response_format_b64"
"""The wire name of a structured-output request: OpenAI's ``response_format`` object as base64url
JSON, no padding (OME-1875). WHY encoded: url4's ``param-value`` admits only ALPHA / DIGIT /
``.-_,:/``, so a JSON object cannot cross as itself; base64url uses only those characters."""

RESPONSE_FORMAT_FIELD = "response_format"
"""The chat body field the decoded object lands in, a standard aigateway parameter (OME-584)."""


def model_params(params: Mapping[str, str]) -> dict[str, object]:
    """Project URL4 parameters into the model request without Runner-owned fields.

    ``response_format_b64`` is the one param whose value is re-spelled on the way: it becomes the
    body's ``response_format`` object, in its place (:func:`_response_format`).

    WHY it is decoded for every caller, not only the judge (OME-1875): this projection is shared
    by the connector, the tool-turn sender and the Router preflight, and none of them knows who
    wrote the expression. So a Candidate expression that sets ``response_format_b64`` sends a
    ``response_format`` object too, which it could not before. That is the gateway's standard
    structured-output parameter (OME-584), asked for by the expression's author; the gateway
    validates the object.
    """
    selected = {key: value for key, value in params.items() if key not in _INTERPRETED_PARAMS}
    owned = sorted(set(selected) & _RUNNER_OWNED_FIELDS)
    if owned:
        raise RunnerRequestError(
            f"expression may not set {', '.join(owned)} — owned by the Runner's declared world",
            code="model_parameter_invalid",
            permanent=True,
        )
    if RESPONSE_FORMAT_B64_PARAM in selected and RESPONSE_FORMAT_FIELD in selected:
        raise RunnerRequestError(
            f"expression sets both {RESPONSE_FORMAT_B64_PARAM} and {RESPONSE_FORMAT_FIELD} — "
            "they are one setting; send one",
            code="model_parameter_invalid",
            permanent=True,
        )
    return {
        (RESPONSE_FORMAT_FIELD if key == RESPONSE_FORMAT_B64_PARAM else key): (
            _response_format(value) if key == RESPONSE_FORMAT_B64_PARAM else _coerce_param(value)
        )
        for key, value in selected.items()
    }


def _response_format(encoded: str) -> dict[str, object]:
    """Decode one ``response_format_b64`` value back into the ``response_format`` object.

    Worked example: ``eyJ0eXBlIjoianNvbl9vYmplY3QifQ`` (22 bytes of JSON, no ``=`` padding) →
    ``{"type": "json_object"}``. The gateway validates the object's shape; this only refuses a
    value that is not base64url JSON for an object, by name, before any gateway call.

    WHY ``strict_json`` and not ``json.loads``: the value can come from a caller-written
    expression. The plain decoder accepts ``NaN``, keeps the last of a repeated key, and raises
    a bare ``RecursionError`` on deep nesting, which no caller of this catches. The strict
    reader refuses all three as ``ValueError``, so each is refused here by name.
    """

    # WHY re-pad: the encoder drops `=`, which url4's param-value does not admit.
    padded: str = encoded + "=" * (-len(encoded) % 4)
    try:
        # WHY validate: the lenient decoder skips characters outside the alphabet, so a garbled
        # value could decode to some other JSON instead of being refused.
        raw: bytes = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        decoded: object = strict_json(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise RunnerRequestError(
            f"{RESPONSE_FORMAT_B64_PARAM} must be base64url-encoded JSON",
            code="model_parameter_invalid",
            permanent=True,
        ) from exc
    if not isinstance(decoded, dict):
        raise RunnerRequestError(
            f"{RESPONSE_FORMAT_B64_PARAM} must encode a JSON object",
            code="model_parameter_invalid",
            permanent=True,
        )
    return decoded


def _coerce_param(value: str) -> object:
    try:
        return json.loads(value)
    except ValueError:
        return value

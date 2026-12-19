"""Over the byte limit, only the root's own ``schema`` member claims the prepared reference form.

FEATURE: Router Recipe extension, Unit 6 prepared definition (C2). STORY: as an
SDK caller whose inline Router quotes the reference schema name in a prompt or note, my over-limit
envelope keeps the declaration and the per-occurrence ADMIT refusal it always had; as an Engine
operator, a genuine over-limit reference claim, however it is spelled, is refused at the run's
scan before any authority opens or any input is read.

INVARIANT: an over-limit text claims the form only when its root object has a ``schema`` member
whose decoded value is ``screamingface.router-spec-ref.v1``; nested and authored data never does.
INVARIANT: the over-limit check never decodes the whole text, only a member key or a ``schema``
value no longer than the longest JSON spelling of the reference schema.
INVARIANT: a root that no JSON decode reads claims nothing, within the limit or over it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from router_ref_support import REF_SCHEMA, reference
from router_support import ROUTER, fixed_definition, router_gateway
from test_router_prepared_executor import _SPEC, _body, _execute, _inline, _prepared, _stored
from test_router_prepared_freeze import _admit, _inline_intent
from test_router_prepared_run import _Opener
from test_router_prepared_scan import _CLAIM, _TOKEN, _padded

from screamingface_engine.router_definition import definition_revision
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_definition_set import (
    freeze_declarations,
    prepared_references,
)
from screamingface_engine.world.router_spec import (
    DEFINITION_INVALID,
    MAX_SPEC_BYTES,
    RouterSpecError,
    parse_router_spec,
)
from screamingface_engine.world.router_spec_ref import definition_reference, inline_router_spec
from url4.core.errors import ResolutionError
from url4.wire.subrequest import quote_prompt as quote

_CONTROL = "regular model prompt"
# WHY: the reference schema with its last character spelled as a JSON escape.
_ESCAPED = f'"{REF_SCHEMA[:-1]}\\u0031"'
# WHY: no JSON spelling of the reference schema is longer than six characters per character.
_LONGEST = 2 + 6 * len(REF_SCHEMA)


def _carried(intent: str) -> str:
    """The C13 block whose ADMIT intent is ``intent`` in URL4's own quoting, escapes and all.

    WHY not `_body`: it pastes the intent inside the block's quotes, where URL4 reads a backslash
    as its own escape, so an escaped claim would never reach the scan as written.
    """
    body = _body()
    assert body.count(f"'{_SPEC}'") == 1
    return body.replace(f"'{_SPEC}'", quote(intent))


def _oversize_inline(where: str, marker: str) -> tuple[str, dict[str, Any]]:
    """An over-limit inline ``router-spec.v1`` text carrying ``marker`` ``where``, and its ``D``."""
    definition = fixed_definition()
    model = definition["candidates"][0]["model"]
    if where == "prompt":
        model["prompt"] = marker
    if where == "nested-schema":
        model["params"]["schema"] = marker
    document = json.loads(_inline_intent(definition, ROUTER))
    if where == "root-member":
        document["note"] = marker
    if where == "root-key":
        document[marker] = "x"
    if where == "root-object":
        document["note"] = {"schema": marker}
    return _padded(json.dumps(document, separators=(",", ":"))), definition


@pytest.mark.parametrize(
    "where", ["prompt", "nested-schema", "root-member", "root-key", "root-object"]
)
def test_an_oversize_inline_envelope_spelling_the_schema_scans_and_admits_like_its_control(
    where: str,
) -> None:
    outcomes: dict[str, tuple[str, str]] = {}
    for name, marker in (("control", _CONTROL), ("token", REF_SCHEMA)):
        text, definition = _oversize_inline(where, marker)
        assert len(text.encode("utf-8")) > MAX_SPEC_BYTES

        assert definition_reference(text) is None
        scanned = freeze_declarations((_admit(ROUTER, text, 1),))
        # INVARIANT: the ordinary inline manifest revision, never a refusal.
        assert scanned.manifest == ((ROUTER, definition_revision(definition)),)
        assert not scanned.by_binding[ROUTER].prepared
        assert prepared_references(scanned) == {}
        # WHY: ADMIT still hands the text to the inline codec, which refuses it per occurrence.
        assert inline_router_spec(text, None) == text
        with pytest.raises(RouterSpecError) as admitted:
            parse_router_spec(inline_router_spec(text, None))
        outcomes[name] = (admitted.value.code, str(admitted.value))

    assert outcomes["token"] == outcomes["control"]
    assert outcomes["control"][0] == DEFINITION_INVALID


_ROOT_CLAIMS = [
    pytest.param(_padded(_CLAIM), id="literal"),
    pytest.param(_padded(_CLAIM).replace(_TOKEN, _ESCAPED), id="escaped-value"),
    pytest.param(_padded(_CLAIM).replace('"schema"', '"sch\\u0065ma"'), id="escaped-key"),
    pytest.param(_padded(_CLAIM[:-1] + f',"router":"{ROUTER}"}}'), id="duplicate-key"),
    pytest.param(
        _padded('{"schema":"screamingface.router-spec.v1",' + _CLAIM[1:]),
        id="inline-schema-then-reference",
    ),
    pytest.param(_padded(_CLAIM[:-1] + ',"extra":NaN}'), id="non-finite"),
    pytest.param(
        _padded(json.dumps(reference(fixed_definition()), separators=(" , ", " : "))),
        id="blank-spelling",
    ),
    # WHY: a decode of the whole text would recurse past its limit; the root scan never does.
    pytest.param(_CLAIM[:-1] + ',"deep":' + "[" * 70_000 + "]" * 70_000 + "}", id="deep-nesting"),
]
# WHY apart: URL4 has no quoted form for a control character, so no run carries these blanks.
_MULTI_LINE = pytest.param(
    _padded(json.dumps(reference(fixed_definition()), indent="\t")).replace(":", "\r\n:", 1),
    id="multi-line",
)


@pytest.mark.parametrize("claim", [*_ROOT_CLAIMS, _MULTI_LINE])
def test_an_oversize_root_claim_is_refused_by_the_reader_and_the_scan(claim: str) -> None:
    assert len(claim.encode("utf-8")) > MAX_SPEC_BYTES
    # INVARIANT: the shared reader itself recognises the claim, however spelled.
    with pytest.raises(RouterSpecError, match="exceeds the byte limit"):
        definition_reference(claim)
    with pytest.raises(RunnerRequestError) as caught:
        freeze_declarations((_admit(ROUTER, claim, 1),))
    assert (caught.value.code, caught.value.permanent) == (DEFINITION_INVALID, True)


def test_over_the_limit_the_claim_check_decodes_no_more_than_a_schema_spelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts = [
        _oversize_inline("prompt", REF_SCHEMA)[0],
        _oversize_inline("root-member", REF_SCHEMA)[0],
        _padded(_CLAIM).replace(_TOKEN, _ESCAPED),
        _padded(_CLAIM),
        # WHY: a root key and a root schema value each longer than any spelling of the names.
        json.dumps({"k" * MAX_SPEC_BYTES: 1, "schema": "x" * MAX_SPEC_BYTES}),
    ]
    decoded: list[int] = []
    loads = json.loads

    def spy(text: str | bytes, *args: Any, **kwargs: Any) -> Any:
        decoded.append(len(text))
        return loads(text, *args, **kwargs)

    outcomes: list[object] = []
    # WHY a context: the stdlib decoder is patched for these reads alone, never for pytest's own.
    with monkeypatch.context() as patched:
        patched.setattr(json, "loads", spy)
        for text in texts:
            try:
                outcomes.append(definition_reference(text))
            except RouterSpecError as exc:
                outcomes.append(exc.code)

    assert outcomes == [None, None, DEFINITION_INVALID, DEFINITION_INVALID, None]
    # INVARIANT (C2-r2): the spy saw the bounded decodes, and none of a whole over-limit text.
    assert decoded
    assert max(decoded) <= _LONGEST


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_CLAIM[:-1], id="unclosed"),
        pytest.param(_CLAIM[:-1] + ",}", id="trailing-comma"),
        pytest.param(_CLAIM + "x", id="trailing-data"),
        pytest.param(_CLAIM[:-1] + ',"a"}', id="key-without-value"),
        pytest.param("[" + _CLAIM + "]", id="array-root"),
        pytest.param(_CLAIM[:-1] + ',"x":["a]}', id="unterminated-nested-string"),
    ],
)
def test_a_root_no_json_decode_reads_claims_nothing_on_either_side_of_the_limit(
    text: str,
) -> None:
    over = " " * MAX_SPEC_BYTES + text
    # WHY: within the limit no decode reads such a root, so it is no claim; over it, neither.
    for intent in (text, over):
        assert definition_reference(intent) is None
        declared = freeze_declarations((_admit(ROUTER, intent, 1),)).by_binding[ROUTER]
        assert (declared.canonical_definition, declared.revision) == (None, None)
        assert not declared.prepared


@pytest.mark.asyncio
async def test_an_oversize_inline_definition_spelling_the_schema_runs_like_its_control() -> None:
    observed: list[tuple[object, ...]] = []
    for marker in (_CONTROL, REF_SCHEMA):
        text, _ = _oversize_inline("prompt", marker)
        gateway = router_gateway()

        run = await _execute(gateway, _inline(_body(text)))

        error = run.error
        observed.append(
            (
                type(error),
                getattr(error, "code", None),
                getattr(error, "permanent", None),
                str(error),
                len(run.frames),
                tuple(gateway.calls()),
                None if run.summary is None else run.summary.error_code,
            )
        )

    # INVARIANT: the prompt's text decides nothing about the run's lifecycle.
    assert observed[0] == observed[1]


@pytest.mark.asyncio
async def test_the_carrier_hands_the_scan_an_escaped_reference_as_written() -> None:
    # WHY a control: the refusals below mean something only if the claim reaches the scan intact.
    observed: list[tuple[object, ...]] = []
    for claim in (_CLAIM, _CLAIM.replace(_TOKEN, _ESCAPED)):
        gateway, opener = router_gateway(), _Opener(_stored())

        run = await _execute(gateway, _prepared(_carried(claim)), opener)

        outcome = None if run.summary is None else run.summary.outcome
        observed.append((run.error, outcome, len(gateway.calls()), opener.entered))

    assert observed[0] == observed[1]
    assert observed[0][:2] == (None, "succeeded")


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", _ROOT_CLAIMS)
async def test_an_oversize_root_claim_beside_a_prepared_question_reads_nothing(claim: str) -> None:
    gateway, opener = router_gateway(), _Opener(_stored())

    run = await _execute(gateway, _prepared(_carried(claim)), opener)

    # INVARIANT: refused at the scan, before the authority, a read or any node.
    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == (DEFINITION_INVALID, True)
    assert run.frames == [] and gateway.calls() == []
    assert run.summary is not None and run.summary.error_code == DEFINITION_INVALID
    assert (opener.entered, opener.authority.authorized, opener.authority.reads) == (0, [], [])

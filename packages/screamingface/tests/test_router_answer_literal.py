"""The inline sf.Router expression keeps the question and every nested prompt exact (C13).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher, the question I pass and the
prompts I author reach the models unchanged: control characters, `$` signs, edge whitespace and
text that looks like URL4 structure included.

INVARIANT: after the root's evaluation of the expression, the Engine's answer route receives the
strict input document `{"input": <question>}` and the compiled Router block byte for byte. The
Engine then parses that document once and evaluates that block once, so anything else here is a
corrupted question, or a nested prompt read one level too early.
WHY a stub route on a url4 node: this is the last point the SDK owns, and it needs no Engine. The
real Engine rows (selected-only calls, exact model messages) are the cross-boundary half.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from url4.dag import run as url4_run
from url4.peer.server import Url4Node

import screamingface as sf
from screamingface._evaluation import inline_router_checks as checks
from screamingface._evaluation.candidate import compile_candidate
from screamingface.errors import PlanningError

_ENDPOINT = "byom_" + "0123456789abcdef" * 2
_MODELS = {label: f"{_ENDPOINT}/{label}" for label in ("general", "code", "math")}
_PLAIN = "Which integral solves this math problem"

QUESTIONS: dict[str, str] = {
    "control_plain": _PLAIN,
    "control_inner_newline": "first line\nsecond line",
    "control_inner_tab": "first\tsecond",
    "dollar_double": "Price is $$50",
    "dollar_math": "Solve $$x^2 + 1 = 0$$",
    "dollar_triple": "$$$",
    "dollar_mixed": "$foo and $$bar",
    "dollar_single": "It costs $5",
    "dollar_input_name": "What does $input mean here?",
    "dollar_admit_name": "Quote $router_1_admit literally",
    "dollar_unicode_escape": "Write \\u0024 as text",
    "edge_trailing_newline": "What is 2+2?\n",
    "edge_leading_newline": "\nWhat is 2+2?",
    "edge_outer_spaces": "  hello\nworld  ",
    "edge_whitespace_only": "   \n\t  ",
    "edge_spaces_no_control": "  padded question  ",
    "edge_empty": "",
    "struct_comma": "apples, oranges\nbananas",
    "struct_paren": "Line 1)\nLine 2",
    "struct_brace": "Line 1}\nLine 2",
    "struct_extra_key": "Line 1, extra: 2\nLine 2",
    "struct_output_key": "Note:\nStep 1, output: wrong",
    "struct_bang_intent": "a)!b",
    "scalar_number": "42\n",
    "scalar_true": "true\n",
    "scalar_null": "null\n",
    "scalar_list": "[1, 2]\n",
    "scalar_object": '{"a": 1}\nexplain',
    "escaped_quotes": "It's a 'quoted' word and \"double\" too",
    "escaped_backslash": "C:\\path\\file and \\n literal",
    "escaped_punct": "a (b) ) c ! d & e %41 + f, g: h # i ? j = k",
    "escaped_unicode": "naive cafe \u00fc \U0001f600 \u2028 sep \u2029 para",
    "escaped_del": "rub\x7fout",
    "escaped_nul": "a\x00b",
    "escaped_c1": "next\x85line",
    "multiline_code": "def f(x):\n    return x + 1\n",
    "multiline_crlf": "line one\r\nline two",
    "multiline_cr": "line one\rline two",
    "multiline_json": '{\n  "a": [1, 2]\n}',
}

# id -> (code-candidate prompt, selector prompt). Each runs with the plain question.
PROMPTS: dict[str, tuple[str | None, str | None]] = {
    "prompt_control": ("Answer briefly.", None),
    "prompt_input_name": ("Mention $input as a literal token.", None),
    "prompt_admit_name": ("Refer to $router_1_admit literally.", None),
    "prompt_double_dollar": ("Format as $$LaTeX$$", None),
    "prompt_single_dollar": ("Costs $5, not $$10.", None),
    "prompt_quotes": ("Say 'it\\'s' and \\ back", None),
    "prompt_newline": ("First line.\nSecond line.", None),
    "selector_prompt_input_name": (None, "Pick one label for $input."),
    "selector_prompt_double_dollar": (None, "Labels cost $$5 each."),
}


def _router(code_prompt: str | None = None, selector_prompt: str | None = None) -> sf.Router:
    code: str | sf.Model = (
        _MODELS["code"] if code_prompt is None else sf.Model(_MODELS["code"], prompt=code_prompt)
    )
    return sf.Router(
        classifier=sf.LLMClassifier(
            _MODELS["general"], labels=["code", "math"], prompt=selector_prompt
        ),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"code": {"model": code}, "math": {"model": _MODELS["math"]}},
        name="literal",
    )


async def _received(expression: str) -> tuple[str, str]:
    node = Url4Node("seam")
    seen: list[tuple[str, str]] = []

    @node.endpoint(checks.ANSWER_ROUTE)
    def answer(request):  # noqa: ANN001, ANN202 - the url4 handler signature
        seen.append((request.context, request.intent))
        return "{}"

    await url4_run(expression, io=node)
    (only,) = seen
    return only


ROWS = [(case_id, question, None, None) for case_id, question in QUESTIONS.items()] + [
    (case_id, _PLAIN, code, selector) for case_id, (code, selector) in PROMPTS.items()
]


@pytest.mark.parametrize(
    ("case_id", "question", "code_prompt", "selector_prompt"), ROWS, ids=[row[0] for row in ROWS]
)
def test_the_answer_route_receives_the_question_document_and_the_block_exactly(
    case_id: str, question: str, code_prompt: str | None, selector_prompt: str | None
) -> None:
    built = _router(code_prompt, selector_prompt)

    context, intent = asyncio.run(_received(checks.inline_expression(built, question)))

    assert json.loads(context) == {"input": question}
    assert intent == checks._block(compile_candidate(built).url4)


@pytest.mark.parametrize("question", list(QUESTIONS.values()), ids=list(QUESTIONS))
def test_the_expression_holds_no_control_character_and_parses_as_one_call(question: str) -> None:
    expression = checks.inline_expression(_router(), question)

    # WHY: url4 quoted text holds no control character; one that slipped through would travel
    # raw and be read as structure.
    assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in expression)
    assert expression.startswith(f"{checks.ANSWER_ROUTE}('")


def test_a_block_holding_a_control_character_is_refused_not_sent_raw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(checks, "_block", lambda compiled: "x\x01y")

    # WHY: url4 quoted text holds no control character; sent raw it would be read as structure.
    with pytest.raises(PlanningError) as refused:
        checks.inline_expression(_router(), _PLAIN)

    assert (refused.value.code, refused.value.details) == (
        "invalid_request",
        {"field": "definition"},
    )

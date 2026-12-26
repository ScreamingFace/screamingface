"""URL4 starts by the capability they need: none, `router-v1`, or placement too (C12, C15, C18)."""

from __future__ import annotations

from urllib.parse import quote as percent

from router_admission_recipes import MORE_WORK, SEEN, UNCOUNTED, UNSEEN
from router_admission_starts import (
    AFTER_A_MODEL,
    BLOCK,
    CALLED,
    FUSED_INLINE,
    MARK,
    MARKED_CALL,
    MARKED_FUSION,
    MEMBER,
    OPEN,
    ORDINARY,
    PROTOCOL,
    READ_MODELS,
    ROOT,
    RUNTIME_PROTOCOL,
    TWO_MODELS,
    asked,
    beside_candidate,
    by_address,
    candidate_of,
    inline,
    instead,
    member,
    rooted,
    second,
    split,
    within,
)
from router_block_support import block
from router_support import choice_definition, fixed_definition, llm_definition, regex_definition
from routing_support import MODELS

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.definition import link_candidate
from screamingface_engine.benchmarks.ensemble.policy import MEMBER_ROUTE as CORRECTIVE_MEMBER_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import ROLE_ROUTE as CORRECTIVE_ROLE_ROUTE
from screamingface_engine.world.branch import KEYWORDS_ROUTE
from screamingface_engine.world.router_steps import (
    ROUTER_ADMIT_ROUTE,
    ROUTER_ANSWER_ROUTE,
    ROUTER_CLASSIFY_ROUTE,
    ROUTER_DECIDE_ROUTE,
    ROUTER_FLOOR_ROUTE,
    ROUTER_JOIN_ROUTE,
    ROUTER_MEMBER_ROUTE,
    ROUTER_OPEN_ROUTE,
)
from url4.wire.subrequest import quote_prompt as quote

BASE = {
    "root": ROOT,
    "root with a choice classifier": rooted(block(choice_definition())),
    "root with an LLM classifier": rooted(block(llm_definition())),
    "root with a regex classifier": rooted(block(regex_definition())),
    "inline answer with a regex classifier": inline(block(regex_definition())),
    "benchmark Candidate with an LLM classifier": link_candidate(
        rooted(block(llm_definition())), RUNTIME_PROTOCOL
    ),
    "root with a Recipe description": rooted(BLOCK, "_sf_recipe:0.0:{kind: 'router'}"),
    "root with a quoted Recipe description": rooted(BLOCK, "_sf_recipe:0.0:'{}'"),
    "root whose Recipe description quotes a route": rooted(
        BLOCK, f"_sf_recipe:0.0:'never call {ROUTER_MEMBER_ROUTE}'"
    ),
    "inline answer": inline(),
    "inline answer to a quoted document": inline().replace("{input: 'hi'}", '\'{"input": "hi"}\''),
    "benchmark Candidate": link_candidate(ROOT, PROTOCOL),
    "benchmark Candidate with a dollar in its text": link_candidate(
        rooted(block(fixed_definition(), "It costs $$5")), PROTOCOL
    ),
    # WHY this benchmark: it also runs a recipe that only the run knows, made from the Candidate.
    "benchmark with a runtime recipe": link_candidate(ROOT, RUNTIME_PROTOCOL),
}
"""One Router that is the root of its recipe: `router-v1`."""

PLACED = {
    "Fusion member": rooted(BLOCK, MEMBER, f"s:1.0:{ORDINARY}", intent="$m $s"),
    "Fusion member in a benchmark": link_candidate(rooted(BLOCK, MEMBER, intent="$m"), PROTOCOL),
    "member beside a root": rooted(BLOCK, MEMBER),
    "two Routers": rooted(BLOCK, f"router_2_block:0.0:{second()}"),
    "Pipeline stage": rooted(
        BLOCK, "last:0.0:/openai/gpt($router_1_block)!'polish'", intent="$last"
    ),
    "block that is not a root": BLOCK,
    "inline answer in a Fusion": f"(a:1.0:{inline()}, s:1.0:{ORDINARY})!'$a $s'",
    "corrective member": f"{CORRECTIVE_MEMBER_ROUTE}('hi')!{quote(ROOT)}",
    "marked root": rooted(BLOCK, f"*m:1.0:{ORDINARY};optional;{MARK}"),
    "mark with no Router": MARKED_FUSION,
    "mark in a benchmark Candidate": link_candidate(MARKED_FUSION, PROTOCOL),
    "mark in a nested group": f"(g:1.0:{MARKED_FUSION}, s:1.0:{ORDINARY})!'$g $s'",
    "mark in an iteration body": f"('[1]')*({MARKED_FUSION[1:-5]})!'go'",
    "member with no Router": member(),
    "step with no Router": f"{ROUTER_OPEN_ROUTE}('x')!'c1'",
    "Router read by address": f"{CANDIDATE_ROUTE}?q={percent(ROOT, safe='')}",
    "step whose intent only the run knows": (
        f"(p:0.0:{ORDINARY}, a:1.0:{ROUTER_OPEN_ROUTE}('x')!'$p')!'$a'"
    ),
    "route only the run knows": f"(p:0.0:{ORDINARY}, a:1.0:{ROUTER_OPEN_ROUTE}?z=$p)!'$a'",
    "mark in a named source's context": f"(a:1.0:{MARKED_CALL})!'$a'",
    "mark in a required source's context": (
        f"(a:1.0:{MARKED_CALL.replace(';optional', ';required')})!'$a'"
    ),
    "mark in a guarded source's context": f"({MARKED_CALL};optional)!'go'",
    "mark in a nested group's context": f"(a:1.0:({MARKED_CALL})!'go')!'$a'",
    "mark in a context beside a root": rooted(BLOCK, f"side:0.0:{MARKED_CALL}"),
    "route the root builds from parts": split(ROOT, "/ensemble/router", "/v1"),
    "mark the root builds from parts": split(MARKED_FUSION, "expand.", "at_most_one=true"),
    "unknown route in a text the root builds": split(
        f"(r:0.0:{ORDINARY}, a:1.0:{ROUTER_OPEN_ROUTE}?z=$r)!'$a'", "/ensemble/router", "/v1"
    ),
    "unknown route in a root's block": rooted(
        within(f"r:0.0:{ORDINARY}, a:0.0:{ROUTER_OPEN_ROUTE}?z=$r")
    ),
    "member in a root's block": rooted(within(f"m:0.0:{member(source="'x'")}")),
    "second Router in a root's block": rooted(within(f"router_2_block:0.0:{second()}")),
    "root whose result is not its Router's": rooted(intent="$router_1_block, polished"),
    "route under ADMIT": f"{ROUTER_ADMIT_ROUTE}/extra('hi')!'{{}}'",
    "answer that runs more than the block": inline(
        rooted(BLOCK, "s:1.0:/openai/gpt($router_1_block)!'hi'")
    ),
    "mark in a root's block": rooted(within(f"side:0.0:{MARKED_CALL}")),
    "last stage of a Pipeline": rooted(AFTER_A_MODEL, f"model_1:0.0:{ORDINARY}"),
    "synthesizer of a Fusion": rooted(AFTER_A_MODEL, TWO_MODELS, READ_MODELS),
    "model beside a root": rooted(BLOCK, "s:1.0:/openai/gpt($router_1_block)!'hi'"),
    "step beside a root": rooted(BLOCK, f"s:0.0:{OPEN}"),
    "join beside a root": rooted(BLOCK, f"s:0.0:{ROUTER_JOIN_ROUTE}?binding=router_1&q=('x')!''"),
    "route under ADMIT beside a root": rooted(
        BLOCK, f"s:0.0:{ROUTER_ADMIT_ROUTE}/extra?binding=router_1&q=('hi')!'{{}}'"
    ),
    "call in a Recipe description": rooted(BLOCK, f"_sf_recipe:0.0:{ORDINARY}"),
    "unnamed source beside a root": rooted(BLOCK, ORDINARY),
    "route only the run knows beside a root": rooted(
        BLOCK, f"p:0.0:{ORDINARY}, a:0.0:{ROUTER_OPEN_ROUTE}?z=$p"
    ),
    "Fusion as an answer's question": f"{ROUTER_ANSWER_ROUTE}({FUSED_INLINE})!'hello'",
    "model as an answer's question": inline().replace("{input: 'hi'}", ORDINARY),
    "answer in a Fusion beside an ordinary answer": (
        f"(c:0.0:{candidate_of(f"{ROUTER_ANSWER_ROUTE}('hi')!{quote(ORDINARY)}")}, "
        f"f:1.0:{FUSED_INLINE})!'$f'"
    ),
    "Candidate call in a Fusion": f"(a:1.0:{candidate_of(ROOT)}, s:1.0:{ORDINARY})!'$a $s'",
    "Candidate call beside a step": f"(c1:1.0:{candidate_of(ROOT)}, x:1.0:{OPEN})!'$c1'",
    "Candidate call in a corrective member": (
        f"{CORRECTIVE_MEMBER_ROUTE}('hi')!{quote(candidate_of(ROOT))}"
    ),
    "Candidate call in an iteration": f"('[1]')*({candidate_of(ROOT)})!'go'",
    "benchmark beside a step": f"({link_candidate(ROOT, PROTOCOL)[1:-4]}, x:0.0:{OPEN})!''",
    "benchmark that runs a step": link_candidate(ROOT, f"(c:0.0:{CALLED}, x:0.0:{OPEN})!'$c'"),
    "benchmark that runs a step as a Candidate": link_candidate(
        ROOT, f"(c:0.0:{CALLED}, x:0.0:{candidate_of(OPEN)})!'$c'"
    ),
    "benchmark that runs a member": link_candidate(
        ROOT, f"(c:0.0:{CALLED}, x:0.0:{CORRECTIVE_MEMBER_ROUTE}('hi')!'$candidate')!'$c'"
    ),
    "benchmark that fuses a model": link_candidate(
        ROOT, f"(c:0.0:{CALLED}, s:0.0:{ORDINARY})!'$c $s'"
    ),
}
"""Every other start that holds a Router call or a C19 mark: `router-placement-v1` too."""

_QUESTION = "question:0.0:'Which integral solves this math problem'"
_FIRST = "($router_1_admit.input)!''"
_OPENS = "router_1_c0:0.0:$router_1_open_c0*("

EXTRA_WORK = {
    "Pipeline stage before the Router": instead(
        _QUESTION, f"model_1:0.0:{ORDINARY}, question:0.0:$model_1"
    ),
    "Fusion before the Router": instead(
        _QUESTION, f"{TWO_MODELS}, question:0.0:'$model_1 $model_2'"
    ),
    "model beside the Router": within(f"extra:1.0:{ORDINARY}"),
    "unnamed model beside the Router": within(ORDINARY),
    "model after the Router": within("last:0.0:/openai/gpt($router_1)!'polish'"),
    "model in ADMIT's context": instead(
        "({input: '$question'})", f"({{input: '$question'}}, side:0.0:{ORDINARY})"
    ),
    "page in ADMIT's context": instead(
        "({input: '$question'})", "({input: '$question'}, https://a.example/x)"
    ),
    "OPEN": within(f"x:0.0:{OPEN}"),
    "OPEN of another Router": within(f"x:0.0:{ROUTER_OPEN_ROUTE}?binding=router_2&q=('x')!'c1'"),
    "OPEN of another word": instead("($router_1_decide)!'c0'", "($router_1_decide)!'c1'"),
    "JOIN": within(f"x:0.0:{ROUTER_JOIN_ROUTE}?binding=router_1&q=('x')!''"),
    "CLASSIFY": within(f"x:0.0:{ROUTER_CLASSIFY_ROUTE}('x')!''"),
    "DECIDE": within(f"x:0.0:{ROUTER_DECIDE_ROUTE}?binding=router_1&q=('x')!''"),
    "FLOOR": within(f"router_1_floor:0.0:{ROUTER_FLOOR_ROUTE}?binding=router_1&q=('x')!''"),
    "route under ADMIT": within(
        f"x:0.0:{ROUTER_ADMIT_ROUTE}/extra?binding=router_1&q=('x')!'{{}}'"
    ),
    "step under the name of another": instead(
        f"router_1_scores:0.0:{ROUTER_CLASSIFY_ROUTE}", "router_1_scores:0.0:/openai/gpt"
    ),
    "Candidate call": within(f"x:0.0:{candidate_of(ORDINARY)}"),
    "corrective member": within(f"x:0.0:{CORRECTIVE_MEMBER_ROUTE}('hi')!{quote(ORDINARY)}"),
    "answer": within(f"x:0.0:{ROUTER_ANSWER_ROUTE}('hi')!{quote(ORDINARY)}"),
    "two calls in one branch": instead(_OPENS, f"{_OPENS}side:0.0:{ORDINARY}, "),
    "branch that no OPEN guards": within(f"router_1_c9:0.0:('[1]')*(m:0.0:{ORDINARY})!'$m'"),
    "branch that a text opens": within(
        f"router_1_open_c9:0.0:'[1]', router_1_c9:0.0:$router_1_open_c9*(m:0.0:{ORDINARY})!'$m'"
    ),
    "branch another OPEN guards": within(
        f"router_1_c9:0.0:$router_1_open_c0*(m:0.0:{ORDINARY})!'$m'"
    ),
    "branch with a reducer": within(
        f"router_1_open_c9:0.0:{ROUTER_OPEN_ROUTE}($router_1_decide)!'c9', "
        f"router_1_c9:0.0:($router_1_open_c9*(m:0.0:{ORDINARY})!'$m')!/openai/gpt"
    ),
    "branch whose result is a call": instead("'$model_1'", "/openai/gpt($model_1)!'polish'"),
    "branch with a selector's route": instead(f"/{MODELS['general']}?", f"{KEYWORDS_ROUTE}?"),
    "branch that reads a model's answer": instead(
        "($router_1_admit.input)!'')!'$model_1'", f"({ORDINARY})!'')!'$model_1'"
    ),
    "branch under no slot's name": within(
        f"router_1_x:0.0:$router_1_open_c0*(m:0.0:{ORDINARY})!'$m'"
    ),
    "DECIDE of another Router": instead("/decide?binding=router_1", "/decide?binding=router_2"),
    "result that is not its JOIN's": BLOCK.removesuffix("'$router_1'") + "'$router_1_decide'",
    "branch that calls a recipe": BLOCK.replace(
        f"/{MODELS['general']}?binding=model_1", f"{CORRECTIVE_MEMBER_ROUTE}?binding=model_1"
    ),
    "second classifier": within(
        f"router_1_open_s:0.0:{ROUTER_OPEN_ROUTE}($router_1_admit)!'classify', "
        f"router_1_sel:0.0:$router_1_open_s*(m:0.0:/openai/gpt{_FIRST})!'$m'"
    ),
    "step bound twice": within(f"router_1_scores:0.0:{ROUTER_CLASSIFY_ROUTE}($router_1_admit)!''"),
    **MORE_WORK,
}
"""The block of a Router with one more piece of work in it: no form of it is a root."""

PLACED |= {
    f"{name}, in the block of {form}": of(body)
    for name, body in EXTRA_WORK.items()
    for form, of in {
        "a root": rooted,
        "an inline answer": inline,
        "a benchmark Candidate": lambda body: link_candidate(rooted(body), PROTOCOL),
    }.items()
}

_PARTS = "p:0.0:'ensemble/router', s:0.0:'v1/open'"
_RUN_MARKED = MARKED_FUSION.replace(")!'go'", ")!'$p'")

BUILT = {
    "address from two parts": f"({_PARTS}, {by_address('/$p/$s', "('x')!'c1'")})!'$a'",
    "member address from two parts": (
        f"(p:0.0:'ensemble/router', s:0.0:'v1/member', {by_address('/$p/$s', "('x')!''")})!'$a'"
    ),
    "address from one built part": (
        f"({_PARTS}, b:0.0:'/$p/$s', {by_address('/$b', "('x')!'c1'")})!'$a'"
    ),
    "address beside a group's answer": (
        f"({_PARTS}, d:0.0:({ORDINARY})!'go', a:1.0:/$p/$s?z=$d)!'$a'"
    ),
    "address from cut words beside a group's answer": (
        f"(p:0.0:'ensem', s:0.0:'ble/router', d:0.0:({ORDINARY})!'go', "
        "a:1.0:/$p$s/v1/open?z=$d)!'$a'"
    ),
    "address from cut words in a group's source": (
        "(p:0.0:('ensem')!'', s:0.0:'ble/router', "
        f"{by_address('/$p$s/v1/open', "('x')!'c1'")})!'$a'"
    ),
    "address from cut words in a group's intent": (
        "(p:0.0:(n:0.0:'sem', w:0.0:'ble/router')!'en$n$2', "
        f"{by_address('/$p/v1/open', "('x')!'c1'")})!'$a'"
    ),
    "address from a row": (
        f"(p:0.0:{ORDINARY}, a:1.0:('[\"ensemble/router\"]')*(b:1.0:/$item/v1/open?z=$p)!'$b')!'$a'"
    ),
    "address that ends in an answer": (f"({by_address('/ensemble/router/$d', "('x')!'c1'")})!'$a'"),
    "address with an answer inside": (f"({by_address('/ensemble/$d/v1/open', "('x')!'c1'")})!'$a'"),
    "address in a Candidate that ends in an answer": asked(
        CANDIDATE_ROUTE, f"/ensemble/$p/v1/open('x')!{quote('c1')}"
    ),
    "Candidate address the run completes": (
        f"(p:0.0:{ORDINARY}, a:1.0:{CANDIDATE_ROUTE}?q=%28x%29%21$p)!'$a'"
    ),
    "ordinary Candidate the run completes": asked(CANDIDATE_ROUTE, "/openrouter/a/b('hi')!'$p'"),
    "address from a row and cut words": (
        "(s:0.0:'ble/router', a:1.0:('[\"ensem\"]')*"
        f"({by_address('/$item$s/v1/open', "('x')!'c1'")})!'$a')!'$a'"
    ),
    "address from a row with an escape": (
        f"('[\"\\\\u0065nsemble/router\"]')*({by_address('/$item/v1/open', "('x')!'c1'")})!'$a'"
    ),
    "rest of a Router address from a row": (
        f"('[\"pen\"]')*({by_address('/ensemble/router/v1/o$item', "('x')!'c1'")})!'$a'"
    ),
    "address from the question of a Candidate and nothing else": (
        f"{CANDIDATE_ROUTE}('ensemble/router')!"
        + quote("(a:1.0:/$input/v1/open?q=%28%27x%27%29%21%27c1%27)!'$a'")
    ),
    "Candidate address with a recipe from a row": (
        f"('[\"x\"]')*(a:1.0:{CANDIDATE_ROUTE}?q=%28x%29%21$item)!'$a'"
    ),
    "code address from a row": "('[\"open\"]')*(a:1.0:('x')!/ensemble/router/v1/$item)!'$a'",
    "recipe from a row": f"('[\"x\"]')*(c:1.0:{CORRECTIVE_MEMBER_ROUTE}('x')!'$item')!'$c'",
    "mark in a benchmark step beside its root": (
        f"(candidate:0.0:{quote(ROOT)}, a:1.0:{CALLED}, "
        f"b:1.0:{MARKED_CALL.replace('/x(', '/benchmarks/a(').replace('/y(', '/benchmarks/b(')})"
        "!'$a $b'"
    ),
    "address from a group's own text": (
        f"(p:0.0:('ensemble/router')!'', {by_address('/$p/v1/open', "('x')!'c1'")})!'$a'"
    ),
    "address from a Candidate's question": (
        f"{CANDIDATE_ROUTE}('ensemble/router')!"
        + quote(f"({by_address('/$input/v1/open', "('x')!'c1'")})!'$a'")
    ),
    "mark in a Candidate the run completes": asked(CANDIDATE_ROUTE, _RUN_MARKED),
    "mark in a corrective member the run completes": asked(CORRECTIVE_MEMBER_ROUTE, _RUN_MARKED),
    "mark in a corrective role the run completes": asked(CORRECTIVE_ROLE_ROUTE, _RUN_MARKED),
    "mark in an answer the run completes": asked(ROUTER_ANSWER_ROUTE, _RUN_MARKED),
    "Candidate that is one of the run's answers": asked(CANDIDATE_ROUTE, "$p"),
    "mark from two parts in a Candidate the run completes": (
        f"(p:0.0:'expand.', s:0.0:'at_most_one=true', d:0.0:{ORDINARY}, "
        f"b:0.0:{quote(MARKED_FUSION.replace(MARK, '$p$s').replace(")!'go'", ")!'$d'"))}, "
        f"c:1.0:{CANDIDATE_ROUTE}('x')!'$b')!'$c'"
    ),
    "Candidate the run completes and only it can read": asked(
        CANDIDATE_ROUTE, f"(a:1.0:$p('x')!{ROUTER_OPEN_ROUTE}, )"
    ),
    "completed Candidate in a completed Candidate": asked(
        CANDIDATE_ROUTE, asked(CANDIDATE_ROUTE, _RUN_MARKED)
    ),
    "completed mark beside a benchmark's root": (
        f"(candidate:0.0:{quote(ROOT)}, p:0.0:/benchmarks/step('x')!'go', "
        f"a:1.0:{CALLED}, b:1.0:{CANDIDATE_ROUTE}('y')!{quote(_RUN_MARKED)})!'$a $b'"
    ),
}
"""Starts that build a Router's address, or a recipe with a Router or a mark, beside a value only
the run knows."""

PLACED |= BUILT | UNSEEN

PLACED |= {
    "mark in a recipe that a benchmark completes": beside_candidate(
        f"{CANDIDATE_ROUTE}('y')!{quote(_RUN_MARKED)}"
    ),
    "mark in a group's text that a benchmark runs": beside_candidate(
        f"{CANDIDATE_ROUTE}('y')!'$g'", f"g:0.0:({quote(MARKED_FUSION)})!'', "
    ),
    "recipe from a row in a benchmark": beside_candidate(
        f"('[\"x\"]')*(c:1.0:{CANDIDATE_ROUTE}('y')!'$item')!'$c'"
    ),
    "recipe that a benchmark completes and only it can read": beside_candidate(
        f"{CANDIDATE_ROUTE}('y')!{quote(f"(a:1.0:$p('x')!{ROUTER_OPEN_ROUTE}, )")}"
    ),
}

PLACED |= {
    "root with a second description": rooted(BLOCK, "_sf_recipe:0.0:'a'", "_sf_recipe:0.0:'b'"),
    "root with a description that reads it": rooted(BLOCK, "_sf_recipe:0.0:{x: $router_1_block}"),
    "optional root": ROOT.replace(")!'$router_1_block'", ";optional)!'$router_1_block'"),
    "root with a param": f"{ROOT};t=5",
    "page as an answer's question": inline().replace("{input: 'hi'}", "https://a.example/x"),
    "benchmark of a Candidate it does not bind": (
        f"(candidate:0.0:'other', c:1.0:{candidate_of(ROOT)})!'$c'"
    ),
    "benchmark of a Candidate that is no text": (
        f"(candidate:0.0:{{a: 'b'}}, c:1.0:{candidate_of(ROOT)})!'$c'"
    ),
}

NEITHER = {
    "ordinary Fusion": f"(a:1.0:{ORDINARY}, b:1.0:{ORDINARY})!'$a $b'",
    "prompt that quotes a route": f"/openai/gpt('hi')!'What does {ROUTER_ADMIT_ROUTE} do?'",
    "prompt that quotes the mark": f"/openai/gpt('hi')!'What does ;{MARK} do?'",
    "context that quotes a call": f"/openai/gpt({quote(ROOT)})!'Explain this'",
    "Candidate that quotes a route": link_candidate(
        f"/openai/gpt('$input')!'Never call {ROUTER_ADMIT_ROUTE}'", RUNTIME_PROTOCOL
    ),
    "context that quotes the mark": f"(a:1.0:/x('What does ;{MARK} do?')!'go')!'$a'",
    # WHY: with no Router text, a route only the run knows is an ordinary call.
    "ordinary route only the run knows": f"(p:0.0:{ORDINARY}, a:1.0:/data/x?z=$p)!'$a'",
    "benchmark that completes an ordinary Candidate": link_candidate(ORDINARY, RUNTIME_PROTOCOL),
    "ordinary data of a Candidate's question": (
        f"{CANDIDATE_ROUTE}('7')!{quote("(a:1.0:/data/$input)!'$a'")}"
    ),
    "ordinary data of a group's text": "(p:0.0:('7')!'', a:1.0:/data/$p)!'$a'",
    "ordinary data of a row": "('[\"1\"]')*(b:1.0:/data/$item)!'$b'",
    "benchmark data of a row": "('[\"1\"]')*(b:1.0:/benchmarks/cases/$item)!'$b'",
    "ordinary data of a row that quotes a Router's route": (
        f"('[\"What does {ROUTER_ADMIT_ROUTE} do?\"]')*(b:1.0:/data/x?z=$item)!'$b'"
    ),
    "ordinary route beside a prompt that quotes a Router's": (
        f"(p:0.0:/openai/gpt('hi')!'What does {ROUTER_ADMIT_ROUTE} do?', a:1.0:/data/x?z=$p)!'$a'"
    ),
    **SEEN,
}
"""Starts with no Router call and no mark: nothing."""

UNREADABLE = {
    "ADMIT with one param too many": f"{ROUTER_ADMIT_ROUTE}?binding=router_1&x=1&q=('hi')!'{{}}'",
    "ADMIT with no param": f"{ROUTER_ADMIT_ROUTE}('hi')!'{{}}'",
    "ADMIT with no spec": f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=('hi')",
    "extra ADMIT beside a root": rooted(
        BLOCK, f"x:0.0:{ROUTER_ADMIT_ROUTE}?binding=router_9&x=1&q=('hi')!'{{}}'"
    ),
    "ADMIT of a declared Router as a reducer": rooted(
        BLOCK, f"x:0.0:(a:1.0:{ORDINARY})!{ROUTER_ADMIT_ROUTE}?binding=router_1"
    ),
    # WHY refused: url4 takes no escape in a call's path.
    "route spelled with an escape": "/ensemble%2Frouter/v1/open('x')!'c1'",
    "malformed root": ROOT[:-20],
    "malformed Candidate": link_candidate(f"({ROUTER_OPEN_ROUTE}", PROTOCOL),
    **UNCOUNTED,
}
"""Starts whose Router calls cannot all be read: never Router-free."""

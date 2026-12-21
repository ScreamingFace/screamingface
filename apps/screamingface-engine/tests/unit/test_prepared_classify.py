"""The three-way reading of a root ``q``, and the one scan that settles an ambiguous one (C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A root ``q`` is prepared when the bounded
lexical read finds a prepared call site, ordinary when it proves that no read of ``q`` can find
one, and ambiguous otherwise. An ambiguous ``q`` is read once by the run's own scan
(`prepared_root_sources`): only a scan that reads all of ``q`` and finds no site makes it ordinary.
INVARIANT: ordinary is a proof: no ``q`` read as ordinary holds a site the run's own scan finds.
INVARIANT: a scan error, depth exhaustion, a malformed carrier or an unreadable root never proves a
``q`` ordinary.
"""

from __future__ import annotations

import pytest
from test_prepared_marker import MARKED, QUESTION_CALL, UNMARKED, broken_claim
from test_router_prepared_executor import _DEFINITION_REF, _body, _inline

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.definition import candidate, link_candidate
from screamingface_engine.benchmarks.medxpert.definition import MEDXPERT
from screamingface_engine.world import gateway_endpoints
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import (
    PREPARED_ROOT_UNREADABLE,
    prepared_get_sources,
    prepared_root_sources,
)
from screamingface_engine.world.prepared_marker import Marking, classify_root
from screamingface_engine.world.router_spec_ref import names_prepared_definition
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE as ADMIT
from screamingface_engine.world.router_steps import ROUTER_ANSWER_ROUTE as ANSWER
from screamingface_engine.world.router_steps import ROUTER_QUESTION_ROUTE as QUESTION
from url4.core.errors import Url4Error
from url4.core.render import render
from url4.dag.execution_carriers import DynamicCall, StaticCall
from url4.wire.subrequest import quote_prompt as quote

_BODY = _body(_DEFINITION_REF)
_PROTOCOL = render(candidate({"question": "What is 2+2?"}, case_id="c1", web_search=False))
# WHY an installed Benchmark's whole protocol: the start a Run stores is the Candidate linked into
# it, the same size for any case count, as the protocol iterates over its Cases.
_MEDXPERT = render(MEDXPERT.protocol(MEDXPERT.case_count))
_INTERPOLATED_QUESTION = quote("$p/question()!" + QUESTION_CALL.partition("!")[2])

# Prepared roots a token-by-token read misses, each a site the run's own scan finds and admits.
MISSED = {
    "answer intent after a space": f"{ANSWER}({{input:'hi'}})! {quote(_BODY)}",
    "answer intent after a tab": f"{ANSWER}({{input:'hi'}})!\t{quote(_BODY)}",
    "answer intent after a newline": f"{ANSWER}({{input:'hi'}})!\n{quote(_BODY)}",
    "admit intent after a space": _inline(_BODY.replace("!'", "! '")),
    "root admit after a space": f"{ADMIT}('hi')! {quote(_DEFINITION_REF)};binding=router_1",
    "bound answer intent": f"(b:0.0:{quote(_BODY)})!{ANSWER}({{input:'hi'}})!$b",
    "bound candidate intent": f"(b:0.0:{quote(_BODY)})!{CANDIDATE_ROUTE}({{input:'hi'}})!$b",
    "positional intent": f"({quote(_BODY)})!{ANSWER}('hi')!$1",
    "nested bound intent": f"(b:0.0:{quote(_BODY)}, a:1.0:{ANSWER}('hi')!$b)!$a",
    "quoted bound intent": f"(b:0.0:{quote(_BODY)})!{ANSWER}({{input:'hi'}})!'$b'",
    "vertical tab before the question": f"{ANSWER}(\x0b{QUESTION_CALL})!{quote(_body())}",
    "no-break space before the question": f"{ANSWER}(\u00a0{QUESTION_CALL})!{quote(_body())}",
    "ideographic space before the question": f"{ANSWER}(\u3000{QUESTION_CALL})!{quote(_body())}",
    "vertical tab before the root": "\x0b" + _inline(_BODY),
    "a quote in the query": f"{ANSWER}?x='a'&q=('hi')!{quote(_BODY)}",
    "a comma in the query": f"{ANSWER}?x=a,b&q=('hi')!{quote(_BODY)}",
    "interpolated admit route": (
        f"(r:0.0:'{ADMIT}', a:1.0:{ANSWER}({{input:'hi'}})!{quote(_BODY.replace(ADMIT, '$r'))})!$a"
    ),
    "benchmark start of a prepared Router": link_candidate(_BODY, _PROTOCOL),
    "medxpert start of a prepared Router": link_candidate(_BODY, _MEDXPERT),
}

# Sites such a read misses that the run's own scan finds and refuses: never ordinary either.
MISSED_REFUSED = {
    "broken root admit after a space": f"{ADMIT}('hi')! {quote(broken_claim())};binding=router_1",
    # WHY: no declaration holds an ADMIT claim with no binding, so no read of it proves none.
    "unbound admit claim after a space": f"{ADMIT}('hi')! {quote(_DEFINITION_REF)}",
    "question as a fusion intent": f"('x')!{QUESTION_CALL}",
    "interpolated question route": (
        f"(p:0.0:'{QUESTION.rpartition('/')[0]}', a:1.0:{ANSWER}('hi')!{_INTERPOLATED_QUESTION})!$a"
    ),
    "broken claim bound to an admit": (
        f"(r:0.0:{quote(broken_claim())}, a:1.0:{ADMIT}('hi')!$r;binding=router_1)!$a"
    ),
}


def _calls(depth: int, intent: str) -> str:
    """A valid root ``depth`` model calls deep, each with ``intent``."""
    q = f"/m/a('x')!{intent}"
    for _ in range(depth):
        q = f"/m/a({q})!{intent}"
    return q


def _answers(depth: int) -> str:
    """A valid root ``depth`` answer intents deep: url4 doubles the escapes at each one."""
    q = "/m/a($input)!'p'"
    for _ in range(depth):
        q = f"{ANSWER}($input)!{quote(q)}"
    return q


# Valid roots with nothing a site could be read from: ordinary with no scan, however deep.
ORDINARY = {
    "deep model calls": _calls(100, "'p'"),
    "deep groups": "(" * 150 + "/m/a('x')!'p'" + ")!'q'" * 150,
    "prose about the question": "/openai/gpt()!'Which router question did the input ask?'",
    "an unterminated quote": UNMARKED["an unterminated quote"],
    "deep braces": UNMARKED["deep braces"],
    "deep quotes": UNMARKED["deep quotes"],
    "empty": UNMARKED["empty"],
}

# Ordinary roots the lexical read cannot settle; the scan reads each whole and finds no site.
SCANNED_ORDINARY = {
    "inline Router": UNMARKED["inline Router"],
    "prose in the inline question": UNMARKED["prose in the inline question"],
    "prose in a model prompt": UNMARKED["prose in a model prompt"],
    "reference in a model prompt": UNMARKED["reference in a model prompt"],
    "reference in a classify intent": UNMARKED["reference in a classify intent"],
    "a longer route": UNMARKED["a longer route"],
    "a bare intent": UNMARKED["a bare intent"],
    "deep model calls that read the input": _calls(10, "'p $input'"),
    "deep answer intents": _answers(10),
    "benchmark start of an inline Router": link_candidate(_body(), _PROTOCOL),
    "benchmark start of a model": link_candidate("/openai/gpt()!'Answer: $input'", _PROTOCOL),
    "medxpert start of an inline Router": link_candidate(_body(), _MEDXPERT),
    "medxpert start of a model": link_candidate("/openai/gpt()!'Answer: $input'", _MEDXPERT),
    # WHY ordinary: a Router behind a dynamic answer call is no declaration, so its ADMIT can
    # read no prepared definition at run time either (`router_admit._frozen_definition`).
    "medxpert start of a Router behind an answer call": link_candidate(_inline(_BODY), _MEDXPERT),
}

# Roots the lexical read cannot settle and the scan cannot read whole: never ordinary.
UNREADABLE = {
    "a truncated reference": UNMARKED["a truncated reference"],
    "a remote route": UNMARKED["a remote route"],
    "a benchmark start whose candidate has no intent": link_candidate("/openai/gpt()", _PROTOCOL),
    "groups past the scan's depth": "(" * 400 + "/m/a($input)!'p'" + ")!'q'" * 400,
}


def _site(q: str) -> bool:
    """Whether the run's own carrier report of ``q`` holds a question call or a prepared claim."""
    try:
        report = vars(gateway_endpoints)["_carriers"](q, chat=False)
    except (Url4Error, ValueError, RecursionError):
        return False
    question = vars(gateway_endpoints)["_QUESTION_PATH"]
    return any(
        isinstance(entry, StaticCall | DynamicCall)
        and question.fullmatch(entry.path or "")
        or isinstance(entry, StaticCall)
        and entry.path == ADMIT
        and names_prepared_definition(entry.final_intent or "")
        for entry in report.entries
    )


@pytest.mark.parametrize("q", MARKED.values(), ids=MARKED.keys())
def test_a_structural_site_is_prepared(q: str) -> None:
    assert classify_root(q) is Marking.PREPARED


@pytest.mark.parametrize(
    "q",
    [*MISSED.values(), *MISSED_REFUSED.values(), *SCANNED_ORDINARY.values(), *UNREADABLE.values()],
    ids=[*MISSED, *MISSED_REFUSED, *SCANNED_ORDINARY, *UNREADABLE],
)
def test_a_root_the_lexical_read_cannot_settle_is_ambiguous(q: str) -> None:
    assert classify_root(q) is Marking.AMBIGUOUS


@pytest.mark.parametrize("q", ORDINARY.values(), ids=ORDINARY.keys())
def test_a_root_with_no_interpolation_route_or_claim_text_is_ordinary(q: str) -> None:
    assert classify_root(q) is Marking.ORDINARY


@pytest.mark.parametrize(
    "spelled",
    [
        pytest.param("\\u0024", id="a JSON escape could spell a claim"),
        pytest.param("$", id="url4 could interpolate a route or a claim"),
        pytest.param(QUESTION, id="the question route"),
        pytest.param(QUESTION.replace("/", "\\/"), id="the question route behind escapes"),
        pytest.param("definition_ref", id="a definition claim key"),
        pytest.param("screamingface.router-spec-ref.v1", id="the definition claim schema"),
    ],
)
def test_one_text_a_site_could_be_read_from_makes_prose_ambiguous(spelled: str) -> None:
    prose = ORDINARY["prose about the question"]

    assert classify_root(prose.replace("router", "router " + spelled)) is Marking.AMBIGUOUS


_ALL = {
    **MARKED,
    **UNMARKED,
    **MISSED,
    **MISSED_REFUSED,
    **ORDINARY,
    **SCANNED_ORDINARY,
    **UNREADABLE,
}


@pytest.mark.parametrize("q", _ALL.values(), ids=_ALL.keys())
def test_no_root_read_as_ordinary_holds_a_site_the_run_reads(q: str) -> None:
    # INVARIANT: the oracle is the run's own carrier report, never the lexical read under test.
    if classify_root(q) is Marking.ORDINARY:
        assert not _site(q)


@pytest.mark.parametrize("q", MISSED.values(), ids=MISSED.keys())
def test_the_oracle_finds_every_missed_site(q: str) -> None:
    # WHY: a vacuous oracle would pass the property above for any read.
    assert _site(q)


@pytest.mark.parametrize("q", MISSED.values(), ids=MISSED.keys())
def test_the_scan_admits_every_missed_root_with_the_inputs_it_reads(q: str) -> None:
    assert prepared_root_sources(q) == prepared_get_sources(q)


@pytest.mark.parametrize("q", MISSED_REFUSED.values(), ids=MISSED_REFUSED.keys())
def test_the_scan_refuses_a_missed_site_its_run_would_refuse(q: str) -> None:
    with pytest.raises(RunnerRequestError) as refused:
        prepared_root_sources(q)

    assert (refused.value.code, refused.value.permanent) == ("invalid_request", True)
    assert str(refused.value) == PREPARED_ROOT_UNREADABLE


@pytest.mark.parametrize("q", SCANNED_ORDINARY.values(), ids=SCANNED_ORDINARY.keys())
def test_a_scan_that_reads_the_whole_root_and_finds_no_site_proves_it_ordinary(q: str) -> None:
    assert prepared_root_sources(q, question=False) is None
    assert prepared_root_sources(q) is None


@pytest.mark.parametrize("q", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_a_root_the_scan_cannot_read_whole_is_never_ordinary(q: str) -> None:
    with pytest.raises(RunnerRequestError) as refused:
        prepared_root_sources(q)

    assert (refused.value.code, refused.value.permanent) == ("invalid_request", True)


def test_depth_exhaustion_is_never_ordinary() -> None:
    # WHY braces: url4's own reader recurses on them, so the scan itself raises RecursionError.
    with pytest.raises(RunnerRequestError):
        prepared_root_sources("{a: " * 3000 + "$x" + "}" * 3000)


def test_the_benchmark_start_of_a_prepared_router_holds_its_definition() -> None:
    sources = prepared_root_sources(MISSED["benchmark start of a prepared Router"], question=False)

    assert sources is not None
    assert [(source.binding, source.kind) for source in sources] == [("router_1", "definition")]


def test_one_scan_reads_one_carrier_report(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []
    inspect = vars(gateway_endpoints)["inspect_execution_carriers"]

    def counted(expression: str, **options: object) -> object:
        built.append(expression)
        return inspect(expression, **options)

    monkeypatch.setitem(vars(gateway_endpoints), "inspect_execution_carriers", counted)
    q = MISSED["bound answer intent"]

    prepared_root_sources(q)

    assert built == [q]

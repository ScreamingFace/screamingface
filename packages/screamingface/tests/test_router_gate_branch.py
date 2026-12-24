"""A sf.Router in a sf.Gate branch is refused when the Gate is written (C15 rule 2, C18).

FEATURE: sf.Router placement (Unit 7). A Router runs only at the root or as a member of the root
sf.Fusion; Gate-branch Router semantics are a later leaf (C18). So sf.Gate refuses a Router in
``then=`` or ``otherwise=`` at construction, as sf.Pipeline does, before any lowering, compile or
I/O. Only the Router: every other recipe keeps its current checks and the stage where it fails.
STORY: as a benchmark author, I put a Router in a Gate branch and get a TypeError naming that
branch when I write the Gate, not a compile error after the Gate was accepted.
"""

from __future__ import annotations

import re
import socket
from collections.abc import Callable
from typing import Any

import pytest
from _router_fixtures import DECODERS

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._surface import gate as gate_module
from screamingface._surface.lowering import lower

_KW = sf.RegexClassifier([("math", r"(?i)\bintegral\b"), ("code", r"python")])
_PANEL = ["provider/p1", "provider/p2", "provider/p3"]
_BUDGET = "sf.WithBudget wraps the whole candidate: use it once, at the root"
_LOOP = (
    "a sf.Gate cannot sit inside a sf.CorrectiveLoop, and a sf.CorrectiveLoop cannot be a "
    "sf.Gate branch"
)


def _router() -> Any:
    return sf.Router(
        classifier=sf.ScoringClassifier("standin/laya"),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={"general": {"model": "provider/general"}, "code": {"model": "provider/code"}},
    )


def _input_gate(branch: str, value: Any) -> Any:
    other = "provider/other"
    if branch == "then":
        return sf.Gate(when=sf.label(_KW) == "math", then=value, otherwise=other)
    return sf.Gate(when=sf.label(_KW) == "math", then=other, otherwise=value)


def _panel_gate(branch: str, value: Any) -> Any:
    if branch == "then":
        return sf.Gate(when=sf.agreement() >= 0.7, then=value, otherwise=sf.Vote())
    return sf.Gate(when=sf.agreement() >= 0.7, then=sf.Vote(), otherwise=value)


_FORMS: dict[str, Callable[[str, Any], Any]] = {"input": _input_gate, "panel": _panel_gate}


class _Unpublished(sf.Recipe):
    name = "unpublished"

    @property
    def _recipe_marker(self) -> None:
        return None


@pytest.fixture
def tripwires(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lowering inside the Gate, a connection or a name lookup fails the test instead of running."""

    def tripped(*args: object, **kwargs: object) -> None:
        raise AssertionError("the Gate reached lowering or I/O before refusing the branch")

    monkeypatch.setattr(gate_module, "_check_by_lowering", tripped)
    monkeypatch.setattr(socket.socket, "connect", tripped)
    monkeypatch.setattr(socket, "getaddrinfo", tripped)


@pytest.mark.usefixtures("tripwires")
@pytest.mark.parametrize("branch", ["then", "otherwise"])
@pytest.mark.parametrize("form", sorted(_FORMS))
def test_a_router_in_a_gate_branch_is_refused_when_the_gate_is_written(
    form: str, branch: str
) -> None:
    # INVARIANT (C18): a branch holds no Router, and the Gate says so before lowering.
    refusal = (
        f"sf.Gate {branch}= cannot hold a sf.Router: in this version a sf.Router runs only at the "
        "root or as a member of the root sf.Fusion"
    )
    with pytest.raises(TypeError, match=f"^{re.escape(refusal)}$"):
        _FORMS[form](branch, _router())


_CATALOG = (
    "a reducer needs the SF Engine operator catalog to compile; evaluate it through a sf.Client"
)
_COMPILE_ERRORS: dict[str, tuple[type[Exception], str]] = {
    "input": (TypeError, "candidate must be a sf.Model or a sf.Pipeline"),
    "panel": (ValueError, _CATALOG),
}


@pytest.mark.parametrize("branch", ["then", "otherwise"])
@pytest.mark.parametrize("form", sorted(_FORMS))
def test_an_unpublished_recipe_in_a_gate_branch_still_fails_where_it_did(
    form: str, branch: str
) -> None:
    # INVARIANT: only the Router moved. Any other recipe is still written and lowered, and fails at
    # compile with the error it had before; the Gate gains no generic recipe check.
    gate = _FORMS[form](branch, _Unpublished())
    candidate = gate if form == "input" else sf.Fanout(_PANEL) >> gate
    lower(candidate)
    error, message = _COMPILE_ERRORS[form]
    with pytest.raises(error, match=f"^{re.escape(message)}$"):
        compile_candidate(candidate)


@pytest.mark.parametrize("branch", ["then", "otherwise"])
@pytest.mark.parametrize(
    ("value", "message"),
    [
        (lambda: sf.WithBudget("provider/a", budget_usd=1), _BUDGET),
        (lambda: sf.CorrectiveLoop(["provider/a", "provider/b"], judge="provider/j"), _LOOP),
    ],
    ids=["with budget", "corrective loop"],
)
def test_the_budget_and_loop_refusals_keep_their_own_errors(
    value: Callable[[], Any], message: str, branch: str
) -> None:
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        _input_gate(branch, value())


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_the_same_router_still_compiles_and_decodes_at_the_root(decoder: str) -> None:
    url4 = compile_candidate(_router()).url4

    DECODERS[decoder](url4)

"""The names one compiled sf.Router occurrence uses: its sources, its evidence and its calls (C15).

FEATURE: Router placement, the direct root Fusion member. A Candidate can hold more than one
Router, so each name comes from the occurrence, never from a constant.
INVARIANT: the default names are the root Router's, which is always number 1 and allocates first;
its bytes do not depend on this module's other names.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from screamingface._evaluation.topology import _RouterCalls
from screamingface._surface.selectors import LLMClassifier, RegexClassifier
from screamingface._surface.steps import Vote

if TYPE_CHECKING:
    from screamingface._evaluation.candidate import _CandidateCompiler
    from screamingface._surface.router import Router


@dataclass(frozen=True, slots=True)
class RouterNames:
    """The names of Router ``number``, whose first candidate call is ``model_{first_model}``."""

    number: int = 1
    first_model: int = 1
    # The number of the selector_N call (an LLMClassifier) or of keywords_N (a RegexClassifier).
    evidence: int = 1
    # The key of the one regex spec in the KEYWORDS intent; the Engine never reads its name.
    keywords_key: str = "sel_1"
    # The subset panel and the synthesis call. INVARIANT (C4): each takes the Candidate's own count,
    # so its suffix need not equal ``number``. A Router with no synthesizer uses neither.
    panel: str = "panel_1"
    synthesis: str = "synthesis_1"

    @property
    def join(self) -> str:
        return f"router_{self.number}"

    @property
    def block(self) -> str:
        return f"{self.join}_block"

    @property
    def admit(self) -> str:
        return f"{self.join}_admit"

    @property
    def decide(self) -> str:
        return f"{self.join}_decide"

    @property
    def floor(self) -> str:
        return f"{self.join}_floor"

    @property
    def member(self) -> str:
        """The member read that a Fusion slot answers with (C18)."""

        return f"{self.join}_member"

    @property
    def input(self) -> str:
        return f"${self.admit}.input"

    @property
    def selector(self) -> str:
        return f"selector_{self.evidence}"

    @property
    def keywords(self) -> str:
        return f"keywords_{self.evidence}"

    def calls(self, router: Router) -> _RouterCalls:
        """The Calls the node and the ADMIT envelope both state, before any call compiles."""

        after = self.first_model + len(router.candidates)
        classified = isinstance(router.classifier, LLMClassifier)
        return _RouterCalls(
            candidates=tuple(f"model_{k}" for k in range(self.first_model, after)),
            classifier=self.selector if classified else None,
            default=None if router.default is None else f"model_{after}",
            synthesizer=None if router.synthesizer is None else self.synthesis,
            synthesizer_kind="vote" if isinstance(router.synthesizer, Vote) else "model",
        )


ROOT = RouterNames()


def allocate(compiler: _CandidateCompiler, router: Router) -> RouterNames:
    """The names of the next Router of ``compiler``.

    WHY the Gate counters: a sibling member can hold a Gate, whose selectors and KEYWORDS source
    use the same names, so one Candidate has one count of each. A Fusion names its panel and its
    synthesis the same way, so a subset Router takes those numbers from the Fusion's counters.
    """

    state = compiler._branch_state()
    state.routers += 1
    evidence, key = 1, ROOT.keywords_key
    if isinstance(router.classifier, LLMClassifier):
        state.selector_calls += 1
        evidence = state.selector_calls
    elif isinstance(router.classifier, RegexClassifier):
        state.keywords += 1
        evidence, key = state.keywords, state.selector_id(router.classifier)
    panel, synthesis = ROOT.panel, ROOT.synthesis
    if router.synthesizer is not None:
        compiler._panel_count += 1
        panel = f"panel_{compiler._panel_count}"
        synthesis = compiler._next_binding("synthesis")
    return RouterNames(
        number=state.routers,
        first_model=compiler._model_count + 1,
        evidence=evidence,
        keywords_key=key,
        panel=panel,
        synthesis=synthesis,
    )


def model_calls_range(router: Router) -> tuple[int, int]:
    """The model calls on the shortest and longest path through one Router block that ends in an
    answer or an abstention (C4).

    WHY not the block's sources: they are gated iterates, which hold their calls as text.
    INVARIANT: only a call on a model route counts, as in a Gate body. A scoring classifier and a
    sf.Vote run on Engine routes, so neither does.
    """

    classifier = int(isinstance(router.classifier, LLMClassifier))
    low = classifier + int(router.default is not None)
    if router.select == "one":
        return low, classifier + 1
    writer = int(not isinstance(router.synthesizer, Vote))
    return low, classifier + len(router.candidates) + writer


__all__ = ["ROOT", "RouterNames", "allocate", "model_calls_range"]

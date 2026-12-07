"""Small public exception hierarchy at the SF Client/Engine boundary."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from uuid import UUID

    from screamingface._reproduction import Reproduction
    from screamingface.report import Report


class ScreamingFaceError(Exception):
    """Base class for expected failures at the public Client interface."""

    _default_code: str = "screamingface_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        permanent: bool | None = None,
        details: object = None,
        hint: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        self.message: str = message
        self.code: str = code or self._default_code
        self.status: int | None = status
        self.permanent: bool | None = permanent
        self.details: object = details
        self.hint: str | None = hint if hint is not None else _default_hint(self.code)
        # WHY on the BASE class and not on ExecutionError alone (OME-967): the failures this
        # id exists to make joinable are the ones BEFORE the first frame — capability mint,
        # run start, WS handshake — and those raise EngineUnavailableError and
        # AuthenticationError, never ExecutionError. Narrowing the field to ExecutionError
        # would leave exactly the class the ticket was filed for without an id.
        self.trace_id: str | None = trace_id
        super().__init__(message)

    @property
    def user_message(self) -> str:
        """Concise safe text for notebooks, CLIs, and other presentation adapters."""

        if self.hint is None:
            return self.message
        return f"{self.message}\n\nHint: {self.hint}"

    @property
    def retryable(self) -> bool | None:
        """Whether retrying may succeed without changing the request."""

        return None if self.permanent is None else not self.permanent

    def _render_traceback_(self) -> list[str]:
        """Render expected failures concisely in IPython without a global exception hook."""

        rendered = [f"{type(self).__name__}: {self.message}"]
        if self.hint is not None:
            rendered.append(f"Hint: {self.hint}")
        rendered.append(f"Code: {self.code}")
        # WHY rendered and not merely retained (OME-967): the Client already receives a
        # traceparent on every event and has zero read sites for it. An id the user cannot
        # read is an id they cannot quote in a report, which is the whole point of holding it.
        if self.trace_id is not None:
            rendered.append(f"Trace: {self.trace_id}")
        return ["\n".join(rendered)]


class _DiagnosticError(ScreamingFaceError):
    """Internal grouping for the stable diagnostic fields on handled errors."""


class AuthenticationError(_DiagnosticError):
    """The configured SF Engine rejected caller authentication."""

    _default_code: str = "authentication_failed"


class PlanningError(_DiagnosticError):
    """An Evaluation could not be resolved or validated safely."""

    _default_code: str = "planning_failed"


class EngineCapabilityError(PlanningError):
    """The configured SF Engine lacks a capability this Evaluation needs (for example reducers)."""

    _default_code: str = "engine_capability_missing"


class ExecutionError(_DiagnosticError):
    """A Run ended without a valid Report.

    ``partial_report`` (ADR-0002) is set only on ``code="candidates_failed"``: the Report of
    the Candidates that succeeded when one or more Candidates of a multi-Candidate Evaluation
    failed, or ``None`` when none succeeded. ``details["failed"]`` maps each failed
    Candidate's name to its code.
    """

    _default_code: str = "execution_failed"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        permanent: bool | None = None,
        details: object = None,
        hint: str | None = None,
        trace_id: str | None = None,
        partial_report: Report | None = None,
    ) -> None:
        # WHY on the error and not a returned Report (spec 2026-09-28 §5, owner Q2): a
        # Report returned as though the Evaluation completed would hide the missing
        # Candidates; dropping it would lose paid results.
        self.partial_report: Report | None = partial_report
        super().__init__(
            message,
            code=code,
            status=status,
            permanent=permanent,
            details=details,
            hint=hint,
            trace_id=trace_id,
        )


class RouterExecutionError(ExecutionError):
    """A sf.Router failed while it ran: the Router's own answer names where and why (C13).

    ``phase`` is the step that failed and ``may_have_billed`` whether a billed attempt ran
    before it, as the Router recorded it. ``run_id`` is the registered Run's ID, or None for a
    call that registered no Run (the inline call).

    ``pinned_cache``, ``capture_status`` and ``capture_partial_reasons`` are what an inline call
    with ``capture=True`` or ``pinned_cache=`` confirmed, as on ``sf.RouterAnswer``: a failed
    capture that sealed a copy names it here, the caller's only way to pin it.
    """

    def __init__(
        self,
        message: str,
        *,
        phase: Literal["input", "admit", "classify", "decide", "generate", "default", "synthesize"],
        code: str,
        run_id: str | None,
        may_have_billed: bool,
        trace_id: str | None = None,
        pinned_cache: str | None = None,
        capture_status: Literal["complete", "partial"] | None = None,
        capture_partial_reasons: tuple[str, ...] = (),
    ) -> None:
        self.phase: Literal[
            "input", "admit", "classify", "decide", "generate", "default", "synthesize"
        ] = phase
        self.run_id: str | None = run_id
        self.may_have_billed: bool = may_have_billed
        self.pinned_cache: str | None = pinned_cache
        self.capture_status: Literal["complete", "partial"] | None = capture_status
        self.capture_partial_reasons: tuple[str, ...] = capture_partial_reasons
        super().__init__(message, code=code, trace_id=trace_id)


class RouterResultError(ExecutionError):
    """A sf.Router call finished, but its result could not be read or decoded (C13).

    The call did its work and may have billed it, so asking again runs it again. ``run_id`` is
    the registered Run's ID, or None for a call that registered no Run (the inline call), which
    has no Run to look up.
    INVARIANT: ``retryable`` is False and ``may_have_billed`` True.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str,
        run_id: str | None,
        status: int | None = None,
        details: object = None,
        hint: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        self.run_id: str | None = run_id
        self.may_have_billed: bool = True
        super().__init__(
            message,
            code=code,
            status=status,
            permanent=True,
            details=details,
            hint=hint,
            trace_id=trace_id,
        )


class ProviderConnectionError(_DiagnosticError):
    """A provider connection could not be read or updated safely."""

    _default_code: str = "provider_connection_failed"

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        code: str | None = None,
        status: int | None = None,
        permanent: bool | None = None,
        details: object = None,
        hint: str | None = None,
    ) -> None:
        self.provider: str | None = provider
        super().__init__(
            message,
            code=code,
            status=status,
            permanent=permanent,
            details=details,
            hint=hint,
        )


class LeaderboardError(_DiagnosticError):
    """A public Scoreboard operation could not be completed safely.

    ``existing_score_id`` is set only on ``code="already_regraded"``: the re-grade the board
    already holds for that source score, so a batch of re-grades can count the source as done.
    """

    _default_code: str = "leaderboard_failed"

    def __init__(
        self,
        message: str,
        *,
        scoreboard_url: str | None = None,
        code: str | None = None,
        status: int | None = None,
        permanent: bool | None = None,
        details: object = None,
        hint: str | None = None,
        existing_score_id: UUID | None = None,
    ) -> None:
        self.scoreboard_url: str | None = scoreboard_url
        # FEATURE (OME-1909): the board names the re-grade that won, so a repeat is not a failure.
        self.existing_score_id: UUID | None = existing_score_id
        if hint is None and code == "scoreboard_unreachable":
            hint = _scoreboard_hint(scoreboard_url)
        super().__init__(
            message,
            code=code,
            status=status,
            permanent=permanent,
            details=details,
            hint=hint,
        )


class ReproductionError(_DiagnosticError):
    """A pinned-cache replay could not start, so there is no Report to judge (OME-1613, Q14).

    ``code`` is ``not_reproducible`` (the published capture is ``partial`` or unknown) or
    ``replay_unsupported`` (the Engine did not replay from the pinned cache). ``reproduction``
    carries the verdict, with its ``reason``.
    """

    _default_code: str = "not_reproducible"

    def __init__(
        self,
        message: str,
        *,
        reproduction: Reproduction,
        code: str | None = None,
        hint: str | None = None,
    ) -> None:
        # WHY an error and not a Report (Q14): a Report always means a run happened. These
        # refusals happen before a run, like the seed and recipe checks, which raise as well.
        self.reproduction: Reproduction = reproduction
        super().__init__(message, code=code, permanent=True, hint=hint)


class MediaUnavailableError(_DiagnosticError):
    """A Case's picture or file could not be opened from the engine (OME-1271).

    ``code`` is ``media_not_kept`` (the engine no longer holds it: a run keeps its pictures 48
    hours), ``media_integrity_mismatch`` (the bytes are not the ones the placeholder names),
    ``media_reference_invalid`` (the placeholder's sha256 is not 64 hex digits), or
    ``media_fetch_failed`` (any other engine answer).
    """

    _default_code: str = "media_fetch_failed"


class EngineUnavailableError(_DiagnosticError):
    """The configured SF Engine could not be reached."""

    def __init__(self, message: str, *, engine_url: str, trace_id: str | None = None) -> None:
        self.engine_url: str = engine_url
        # WHY this subclass forwards the id and its two siblings do not (OME-967): this is
        # the error of the pre-first-frame failures — capability mint, run start, WS
        # handshake. `ProviderConnectionError` and `LeaderboardError` are raised on paths
        # that originate no client trace today; they gain the parameter when they do.
        super().__init__(
            message,
            code="engine_unreachable",
            permanent=False,
            hint=_engine_hint(engine_url),
            trace_id=trace_id,
        )


def _default_hint(code: str | None) -> str | None:
    if code == "engine_unreachable":
        return "Check that the configured SF Engine is running and reachable."
    if code == "authentication_required":
        return "Call `client.login()` and retry the operation."
    return None


def _engine_hint(engine_url: str) -> str:
    hostname = urlsplit(engine_url).hostname
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        return (
            "Start the local Engine with `uv run url4-cloud serve --local`, "
            "or configure a different `engine_url`."
        )
    return (
        "Check that the configured SF Engine is running and reachable, "
        "or configure a different `engine_url`."
    )


def _scoreboard_hint(scoreboard_url: str | None) -> str:
    hostname = urlsplit(scoreboard_url).hostname if scoreboard_url is not None else None
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        return (
            "Start the local stack with `screamingface up`, or configure a different "
            "`scoreboard_url`."
        )
    return (
        "Check that the configured Scoreboard is reachable, "
        "or configure a different `scoreboard_url`."
    )


__all__ = [
    "AuthenticationError",
    "EngineCapabilityError",
    "EngineUnavailableError",
    "ExecutionError",
    "LeaderboardError",
    "MediaUnavailableError",
    "PlanningError",
    "ProviderConnectionError",
    "ReproductionError",
    "RouterExecutionError",
    "RouterResultError",
    "ScreamingFaceError",
]

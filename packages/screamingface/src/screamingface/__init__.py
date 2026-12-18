"""ScreamingFace — evaluate composable Candidate Recipes on research Benchmarks."""

from screamingface import (
    analytics,
    benchmarks,
    budget,
    cache,
    chat,
    connections,
    events,
    leaderboards,
    models,
    reports,
    runs,
)
from screamingface._default_client import (
    classify,
    close,
    configure,
    connect,
    disconnect,
    evaluate,
    fetch_media,
)
from screamingface._reproduction import Reproduction, ReproductionOutcome
from screamingface._samples import samples
from screamingface._signals import signal
from screamingface._surface.budget import Estimate, WithBudget
from screamingface._surface.cascade import Cascade, escalate_if, unanswered
from screamingface._surface.fanout import Fanout
from screamingface._surface.fusion import Fusion
from screamingface._surface.gate import Gate
from screamingface._surface.judge import Judge, JudgePick
from screamingface._surface.outcomes import abstain, fail
from screamingface._surface.prepared import PreparedRouterDefinition, PreparedRouterQuestion
from screamingface._surface.refs import agreement, answered, field
from screamingface._surface.router import Router, RoutingPolicy, ScoringClassifier
from screamingface._surface.selectors import LLMClassifier, RegexClassifier, label, labels
from screamingface._surface.steps import (
    ArgMax,
    ArgMin,
    Concat,
    Filter,
    First,
    Mean,
    Median,
    Merge,
    Rank,
    SimilarityVote,
    Vote,
)
from screamingface._surface.synthesize import Synthesize
from screamingface._ui.connections import ConnectionPanel
from screamingface._version import resolve_version
from screamingface.answer import Answer
from screamingface.blocks import Extract, matches
from screamingface.chat_completion import (
    AsyncChatStream,
    ChatChoice,
    ChatChunkChoice,
    ChatCompletion,
    ChatCompletionChunk,
    ChatDelta,
    ChatDeltaToolCall,
    ChatFunctionCall,
    ChatMessage,
    ChatStream,
    ChatToolCall,
    ChatUsage,
    FinalStep,
    InferenceInfo,
)
from screamingface.classification import Classification, LabelScore
from screamingface.client import AsyncClient, Client
from screamingface.connections import AsyncOAuthFlow, Connection, OAuthFlow
from screamingface.corrective import CorrectiveLoop, SelfCorrective
from screamingface.credit import CreditAmount, CreditStatus, credits
from screamingface.discovery import (
    Benchmark,
    BenchmarkInfo,
    ModelCapability,
    ModelDetails,
    ModelInfo,
    ModelParameter,
    ModelParameterSchema,
)
from screamingface.errors import (
    AuthenticationError,
    EngineCapabilityError,
    EngineUnavailableError,
    ExecutionError,
    LeaderboardError,
    MediaUnavailableError,
    PlanningError,
    ProviderConnectionError,
    ReproductionError,
    RouterExecutionError,
    RouterResultError,
    ScreamingFaceError,
)
from screamingface.events import Event
from screamingface.fields import FieldRule
from screamingface.inference import InferenceEndpoint
from screamingface.leaderboard import (
    Leaderboard,
    LeaderboardBaseline,
    LeaderboardEntry,
    LeaderboardInfo,
    LeaderboardRankingNotice,
    LeaderboardScore,
    ScoreMetadataEvent,
)
from screamingface.media import CaseMedia, FetchedMedia
from screamingface.model import Model
from screamingface.operation import OperationInfo
from screamingface.pipeline import Pipeline
from screamingface.recipe import Recipe
from screamingface.report import (
    CandidateResult,
    CaseGrade,
    CaseResult,
    Check,
    Evidence,
    EvidenceProducer,
    Failure,
    MemberResult,
    OperationAccounting,
    OperationCache,
    Report,
    Usage,
)
from screamingface.routing import (
    RoutedAnswer,
    RouterAnswer,
    RouterDecisionPolicy,
    RouterQuorum,
    RouterScoreEvidence,
    RouterSelectorEvidence,
    RouterSynthesis,
)
from screamingface.runs import CandidateRun, Run, RunProgress
from screamingface.signal_sources import Consistency, Entropy, Logprob, Sum, Verbalized
from screamingface.source import REQUEST, DataSource
from screamingface.url4 import Url4
from screamingface.warnings import (
    CascadeSeedWarning,
    DuplicateMembersWarning,
    EvaluationWarning,
    FixedSeedSittingWarning,
    IgnoredParameterWarning,
    JudgeWriterWarning,
)

# The installed distribution's version, resolved once at import — see `_version.py`.
__version__ = resolve_version()

# FEATURE: default-on analytics with best-effort disclosure and explicit opt-out.
# WHY offer_at_import: in Colab, setup must finish while the importing cell still runs.
from screamingface._analytics.prompt import offer_at_import as _offer_analytics

_offer_analytics()
del _offer_analytics

__all__ = [
    "CreditAmount",
    "CreditStatus",
    "credits",
    "analytics",
    "__version__",
    "reports",
    "runs",
    "Answer",
    "ArgMax",
    "ArgMin",
    "AsyncClient",
    "AuthenticationError",
    "Benchmark",
    "BenchmarkInfo",
    "CaseGrade",
    "CaseMedia",
    "CaseResult",
    "CandidateResult",
    "CandidateRun",
    "Check",
    "Classification",
    "classify",
    "Client",
    "Concat",
    "Connection",
    "ConnectionPanel",
    "Consistency",
    "CorrectiveLoop",
    "AsyncOAuthFlow",
    "close",
    "configure",
    "connect",
    "connections",
    "disconnect",
    "DuplicateMembersWarning",
    "Evidence",
    "EvidenceProducer",
    "Event",
    "EngineCapabilityError",
    "EngineUnavailableError",
    "Entropy",
    "ExecutionError",
    "Extract",
    "Fanout",
    "EvaluationWarning",
    "evaluate",
    "fetch_media",
    "samples",
    "Failure",
    "FetchedMedia",
    "FieldRule",
    "Filter",
    "First",
    "FixedSeedSittingWarning",
    "Fusion",
    "WithBudget",
    "Cascade",
    "CascadeSeedWarning",
    "Estimate",
    "Gate",
    "RegexClassifier",
    "LLMClassifier",
    "Router",
    "PreparedRouterDefinition",
    "PreparedRouterQuestion",
    "RoutingPolicy",
    "ScoringClassifier",
    "Judge",
    "JudgePick",
    "JudgeWriterWarning",
    "LabelScore",
    "Leaderboard",
    "LeaderboardBaseline",
    "LeaderboardEntry",
    "LeaderboardError",
    "LeaderboardInfo",
    "LeaderboardRankingNotice",
    "LeaderboardScore",
    "Logprob",
    "matches",
    "MediaUnavailableError",
    "MemberResult",
    "Mean",
    "Median",
    "Merge",
    "Model",
    "ModelCapability",
    "ModelDetails",
    "ModelInfo",
    "ModelParameter",
    "ModelParameterSchema",
    "OperationInfo",
    "OAuthFlow",
    "PlanningError",
    "Pipeline",
    "ProviderConnectionError",
    "ReproductionError",
    "Rank",
    "Recipe",
    "Report",
    "Reproduction",
    "ReproductionOutcome",
    "RoutedAnswer",
    "RouterAnswer",
    "RouterDecisionPolicy",
    "RouterExecutionError",
    "RouterQuorum",
    "RouterResultError",
    "RouterScoreEvidence",
    "RouterSelectorEvidence",
    "RouterSynthesis",
    "Run",
    "RunProgress",
    "ScoreMetadataEvent",
    "ScreamingFaceError",
    "SelfCorrective",
    "SimilarityVote",
    "Sum",
    "DataSource",
    "REQUEST",
    "Synthesize",
    "signal",
    "OperationAccounting",
    "OperationCache",
    "Usage",
    "Url4",
    "Vote",
    "Verbalized",
    "abstain",
    "agreement",
    "answered",
    "benchmarks",
    "budget",
    "cache",
    "chat",
    "escalate_if",
    "events",
    "fail",
    "field",
    "label",
    "labels",
    "leaderboards",
    "models",
    "unanswered",
    "InferenceEndpoint",
    "ChatCompletion",
    "ChatChoice",
    "ChatMessage",
    "ChatToolCall",
    "ChatFunctionCall",
    "ChatUsage",
    "ChatCompletionChunk",
    "ChatChunkChoice",
    "ChatDelta",
    "ChatDeltaToolCall",
    "ChatStream",
    "AsyncChatStream",
    "InferenceInfo",
    "FinalStep",
    "IgnoredParameterWarning",
]

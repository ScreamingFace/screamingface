"""A data source as a recipe value: ``sf.DataSource`` and the request marker ``sf.REQUEST``.

FEATURE: SyftHub route, plan units U9, U12 and U13, PD32, PD48, PD49 and PD54 (spec
docs/spec/2026-12-03-syfthub-search-route.md, D16.1, D16.2, D17.2 and D17.3). A source is a leaf
recipe of the same type as ``sf.Model``: the compiler writes it as one named call of the route
of its provider (``/syfthub``) with weight 0.0, and a later step reads its documents. The
client checks only the form of each argument; the Engine stays the authority.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, final

from screamingface.recipe import OPTIONAL_MEMBERS_ONLY, Recipe, _name, _optional, _text

if TYPE_CHECKING:
    from collections.abc import Mapping

    from screamingface.model import Model

# INVARIANT: the characters of spec D2, as the route checks them (the Engine's
# world/syfthub_source.py _SOURCE_ID). ASCII only, so a look-alike digit or letter is refused.
_SYFTHUB_ID = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", re.ASCII)
# WHY: the HTTP client of the route resolves a part that is "." or "..", and the request then
# goes to another Hub path (spec D2, 2026-12-06), so the route refuses such a part. The rule
# applies to the parts after the provider.
_DOT_PARTS = frozenset({".", ".."})
MAX_LIMIT = 20
DEFAULT_LIMIT = 5
QUERY_TYPE = "sf.DataSource query must be a string, sf.REQUEST or a sf.Model"
QUERY_MODEL_CONTEXT = (
    "sf.DataSource query model cannot have context=: a query model reads only the input of the step"
)
# WHY the shared rule: the rule of a sf.Fanout member has one text (recipe.OPTIONAL_MEMBERS_ONLY).
QUERY_MODEL_OPTIONAL = f"sf.DataSource query model cannot be optional: {OPTIONAL_MEMBERS_ONLY}"


@dataclass(frozen=True, slots=True)
class _Provider:
    """One provider of sources (PD49): the route of its call, the rule of its id and the form
    that a refusal shows."""

    route: str
    id_rule: re.Pattern[str]
    form: str


# FEATURE (PD49, spec D17.2): the one frozen table of providers. No registry and no plug-in: a
# new provider is a new row here and a new route in the Engine.
PROVIDERS: Mapping[str, _Provider] = MappingProxyType(
    {"syfthub": _Provider(route="/syfthub", id_rule=_SYFTHUB_ID, form="syfthub/owner/slug")}
)


@final
class _Request:
    """The marker of ``query=sf.REQUEST``: the request of the run in each position (PD51)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "sf.REQUEST"

    def __reduce__(self) -> str:
        # WHY: a copy or a pickle gives the one marker back, so equality stays identity.
        return "REQUEST"


REQUEST = _Request()


@dataclass(frozen=True, slots=True, init=False)
class DataSource(Recipe):
    """Ask one data source for documents: a leaf recipe step with no model call.

    ``source`` is the id ``<provider>/<id of the provider>``, for example
    ``syfthub/owner/slug`` (PD49). The value keeps the full id. ``query`` is the text to search
    for, ``sf.REQUEST``, or a ``sf.Model`` that writes the query. ``sf.REQUEST`` is the request of
    the run in each position of a recipe (in a benchmark the Case input, in a chat call the
    conversation). A text query and ``sf.REQUEST`` are not the output of a stage. A query model
    gets the input that the step of the source gets: at the start of a recipe the request, after a
    stage the output of that stage, for a ``sf.Fanout`` member the input of the block, and in
    ``context=`` the input of that model. Its answer is the query. A query model with no prompt
    gets a default prompt of the client. It cannot have ``context=`` or ``optional=True``. A
    string is always query text. The query has no default. ``limit`` is the most documents to get,
    from 1 to 20. ``name`` defaults to the last part of the id. ``optional=True`` is for a
    ``sf.Fanout`` member, as for a model.

    A source gives documents, not an answer: a recipe must end with a model step or a block. The
    value holds no token and no Hub address; the Engine has them.
    """

    source: str
    query: str | _Request | Model
    limit: int
    name: str
    optional: bool
    _explicit_name: str | None

    def __init__(
        self,
        source: str,
        *,
        query: str | _Request | Model,
        limit: int = DEFAULT_LIMIT,
        name: str | None = None,
        optional: bool = False,
    ) -> None:
        selected = _source_id(source)
        explicit = None if name is None else _name(name, "source name")
        object.__setattr__(self, "source", selected)
        object.__setattr__(self, "query", _query(query))
        object.__setattr__(self, "limit", _limit(limit))
        object.__setattr__(
            self, "name", selected.rsplit("/", 1)[1] if explicit is None else explicit
        )
        object.__setattr__(self, "optional", _optional(optional))
        object.__setattr__(self, "_explicit_name", explicit)

    @property
    def _recipe_marker(self) -> None:
        return None

    __hash__: ClassVar[Any] = None

    def __repr__(self) -> str:
        return source_text(self, "")

    def fetch(self) -> str:
        """Ask the source one time and give its documents as text. For tests only.

        Use it to check a source id, a query and a token before a paid run. It uses the default
        client and calls no model. It reads the capabilities of the SF Engine, gets a run token, and
        then sends one search request. It does not try again and does not wait for a later
        answer. It uses the SyftHub connection of the default client: call
        ``sf.connect("syfthub", api_key=...)`` first.

        Raises:
            ValueError: the query is ``sf.REQUEST`` or a ``sf.Model``, or the default client has
                no SyftHub connection.
            EngineCapabilityError: the SF Engine does not have the SyftHub route.
            ExecutionError: the route refused the call (the error has the route's code), or no
                final answer came (code ``source_outcome_unknown``).
            AuthenticationError: the SF Engine refused the caller.
            EngineUnavailableError: the SF Engine could not be reached.
        """

        from screamingface._engine.source_fetch import fetch

        return fetch(self)


def source_text(source: DataSource, prefix: str) -> str:
    """The code of a source, each name after ``prefix`` (``""`` for the repr, ``"sf."`` for code).

    The marker always shows as ``sf.REQUEST``, its one public name. A query model names
    ``sf.Model`` with the same prefix as its source.
    """

    if isinstance(source.query, str):
        query = repr(source.query)
    elif isinstance(source.query, _Request):
        query = "sf.REQUEST"
    else:
        # WHY model_text and never the bare route string: a str query is query text (PD54).
        from screamingface.model import model_text

        query = model_text(source.query, prefix)
    arguments = [repr(source.source), f"query={query}"]
    if source.limit != DEFAULT_LIMIT:
        arguments.append(f"limit={source.limit!r}")
    if source._explicit_name is not None:
        arguments.append(f"name={source.name!r}")
    if source.optional:
        arguments.append("optional=True")
    return f"{prefix}DataSource({', '.join(arguments)})"


def is_source_id(value: object) -> bool:
    """Whether ``value`` is a well-formed full id: one form rule for the value and the reader."""

    return isinstance(value, str) and _split(value) is not None


def call_parts(source_id: str) -> tuple[str, str]:
    """The route of the provider and the id of the provider (PD49, PD50), for example
    ``('/syfthub', 'nasa/news')`` for ``syfthub/nasa/news``."""

    split = _split(source_id)
    if split is None:
        raise ValueError(_id_refused(source_id))
    provider, provider_id = split
    return provider.route, provider_id


def id_of_call(route: str, provider_id: str) -> str | None:
    """The full id of a call: the provider whose route is ``route``, then ``provider_id``; None
    when no provider has that route."""

    for name, provider in PROVIDERS.items():
        if provider.route == route:
            return f"{name}/{provider_id}"
    return None


def _split(value: str) -> tuple[_Provider, str] | None:
    """The provider and the id of the provider, or None when ``value`` is not a full id."""

    name, _, rest = value.partition("/")
    provider = PROVIDERS.get(name)
    if (
        provider is None
        or provider.id_rule.fullmatch(rest) is None
        or not _DOT_PARTS.isdisjoint(rest.split("/"))
    ):
        return None
    return provider, rest


def _id_refused(value: object) -> str:
    """The text of a refused id: the known providers and the form of each (PD49), then the part
    that is wrong."""

    known = ", ".join(sorted(PROVIDERS))
    forms = ", ".join(provider.form for provider in PROVIDERS.values())
    return (
        f"sf.DataSource id must be '<provider>/<id of the provider>' with a known provider "
        f"({known}), for example {forms}: each part has only letters, digits, '.', '_' and '-', "
        f"and no part is '.' or '..'; not {value!r}{_id_reason(value)}"
    )


def _id_reason(value: object) -> str:
    """The part of a refused id that is wrong, as the end of its text; "" when value is not text."""

    if not isinstance(value, str):
        return ""
    name = value.partition("/")[0]
    provider = PROVIDERS.get(name)
    if provider is None:
        return f": {name!r} is not a known provider"
    return f": the id after {name + '/'!r} does not have the form {provider.form}"


def _source_id(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("sf.DataSource id must be a string")
    if not is_source_id(value):
        raise ValueError(_id_refused(value))
    return value


def _query(value: object) -> str | _Request | Model:
    # WHY identity: equality of the marker is identity, so only the one sf.REQUEST is accepted.
    if value is REQUEST:
        return REQUEST
    if isinstance(value, str):
        # PD54: a string is always the text of the query, never a model route.
        return _text(value, "sf.DataSource query")
    # WHY lazy: model.py imports this module.
    from screamingface.model import Model

    if not isinstance(value, Model):
        raise TypeError(QUERY_TYPE)
    if value.context is not None:
        raise ValueError(QUERY_MODEL_CONTEXT)
    if value.optional:
        raise ValueError(QUERY_MODEL_OPTIONAL)
    return value


def _limit(value: object) -> int:
    # WHY the bool check: bool is an int subclass, and True is not a limit.
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("sf.DataSource limit must be an integer")
    if not 1 <= value <= MAX_LIMIT:
        raise ValueError(f"sf.DataSource limit must be from 1 to {MAX_LIMIT}, not {value}")
    return value


__all__ = ["REQUEST", "DataSource"]

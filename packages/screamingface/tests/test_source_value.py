"""DS-1, DS-2 and the context rows of SV-12: the data source value sf.DataSource, sf.REQUEST and
context=.

FEATURE: a data source in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md, D16.1 and D17.2; plan units U9 and U12, PD32,
PD37, PD48, PD49 and PD51).

STORY: as an SDK user, I write a source as a frozen recipe value. A wrong argument raises when I
build the value, before any compile or request.
"""

from __future__ import annotations

import copy
import dataclasses
import pickle
from typing import Any, cast

import pytest

import screamingface as sf
from screamingface.recipe import OPTIONAL_MEMBERS_ONLY
from screamingface.source import call_parts, id_of_call

_SOURCE = "syfthub/nasa/news"


@pytest.mark.parametrize(
    ("arguments", "error", "text"),
    [
        ({"source": "nasa/news"}, ValueError, "sf.DataSource id"),
        ({"source": "other/nasa/news"}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub"}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub/"}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub/nasa"}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub/nasa/news/more"}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub/./news"}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub/nasa/.."}, ValueError, "sf.DataSource id"),
        ({"source": "syfthub/nasa/nеws"}, ValueError, "sf.DataSource id"),
        ({"source": " syfthub/nasa/news"}, ValueError, "sf.DataSource id"),
        ({"source": "https://a/b"}, ValueError, "sf.DataSource id"),
        ({"source": 7}, TypeError, "sf.DataSource id"),
        ({"query": " "}, ValueError, "sf.DataSource query"),
        ({"query": ""}, ValueError, "sf.DataSource query"),
        ({"query": 7}, TypeError, "sf.DataSource query"),
        ({"query": None}, TypeError, "sf.DataSource query"),
        ({"limit": 0}, ValueError, "limit"),
        ({"limit": 21}, ValueError, "limit"),
        ({"limit": True}, TypeError, "limit"),
        ({"limit": 1.5}, TypeError, "limit"),
        ({"name": ""}, ValueError, "source name"),
        ({"name": 3}, TypeError, "source name"),
        ({"optional": "yes"}, TypeError, "optional"),
    ],
    ids=[
        "id-no-provider",
        "id-unknown-provider",
        "id-provider-alone",
        "id-provider-and-slash",
        "id-one-part-too-few",
        "id-one-part-too-many",
        "id-dot-part",
        "id-dot-dot-part",
        "id-not-ascii",
        "id-white-space",
        "id-scheme",
        "id-not-text",
        "blank-query",
        "empty-query",
        "query-7",
        "query-none",
        "limit-0",
        "limit-21",
        "limit-true",
        "limit-float",
        "empty-name",
        "name-not-text",
        "optional-yes",
    ],
)
def test_each_wrong_argument_raises_when_the_value_is_built(
    arguments: dict[str, object], error: type[Exception], text: str
) -> None:
    """SV-1, DS-1: each wrong argument raises when the value is built; the message names it."""

    given: dict[str, object] = {"source": _SOURCE, "query": "what happened", **arguments}
    source = given.pop("source")
    with pytest.raises(error, match=text):
        sf.DataSource(cast(Any, source), **cast(Any, given))


@pytest.mark.parametrize("source", ["nasa/news", "other/x/y"])
def test_an_id_refusal_lists_the_providers_and_the_form(source: str) -> None:
    """DS-1: the refusal names the known providers and the form syfthub/owner/slug (PD49)."""

    with pytest.raises(ValueError) as error:
        sf.DataSource(source, query="q")

    assert "known provider (syfthub)" in str(error.value)
    assert "syfthub/owner/slug" in str(error.value)


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("nasa/news", "'nasa' is not a known provider"),
        ("other/x/y", "'other' is not a known provider"),
        ("syfthub/a", "the id after 'syfthub/' does not have the form syfthub/owner/slug"),
        ("syfthub/a/b/c", "the id after 'syfthub/' does not have the form syfthub/owner/slug"),
        ("syfthub/../b", "the id after 'syfthub/' does not have the form syfthub/owner/slug"),
    ],
    ids=["old-form", "unknown-provider", "too-few-parts", "too-many-parts", "dot-part"],
)
def test_an_id_refusal_names_the_part_that_is_wrong(source: str, reason: str) -> None:
    """DS-1: the refusal also says which part of the id is wrong."""

    with pytest.raises(ValueError) as error:
        sf.DataSource(source, query="q")

    assert str(error.value).endswith(reason)


def test_a_source_has_no_default_query() -> None:
    """SV-1: the query has no default (owner decision A15)."""

    with pytest.raises(TypeError):
        cast(Any, sf.DataSource)(_SOURCE)


@pytest.mark.parametrize(
    "source",
    ["syfthub/nasa/news", "syfthub/a.b-c/d_e", "syfthub/N4/x.y", "syfthub/a/...", "syfthub/..a/b"],
)
def test_a_well_formed_source_id_is_accepted(source: str) -> None:
    """DS-1: the characters of spec D2 are accepted; only a part that is "." or ".." is refused.
    The value keeps the full id, and its name is the last part of the id."""

    value = sf.DataSource(source, query="q")

    assert value.source == source
    assert value.name == source.rsplit("/", 1)[1]


def test_the_call_parts_of_an_id() -> None:
    """DS-1, PD49: a full id gives its route and its provider id; an id with no provider raises."""

    assert call_parts("syfthub/nasa/news") == ("/syfthub", "nasa/news")
    with pytest.raises(ValueError, match="sf.DataSource id"):
        call_parts("nasa/news")
    assert id_of_call("/syfthub", "nasa/news") == "syfthub/nasa/news"
    assert id_of_call("/other", "x/y") is None


def test_the_defaults_and_the_limits_of_a_source() -> None:
    """SV-1: the default name is the slug, the default limit is 5, and 1 and 20 are accepted."""

    value = sf.DataSource(_SOURCE, query="q")

    assert (value.name, value.limit, value.optional) == ("news", 5, False)
    assert sf.DataSource(_SOURCE, query="q", limit=1).limit == 1
    assert sf.DataSource(_SOURCE, query="q", limit=20).limit == 20
    assert sf.DataSource(_SOURCE, query="q", name="docs").name == "docs"


def test_the_value_is_frozen_and_equal_values_are_equal() -> None:
    """DS-2: the value is frozen, and two values built with equal arguments are equal."""

    value = sf.DataSource(_SOURCE, query="what happened", limit=3)

    with pytest.raises(dataclasses.FrozenInstanceError):
        cast(Any, value).query = "other"
    assert value == sf.DataSource(_SOURCE, query="what happened", limit=3)
    assert value != sf.DataSource(_SOURCE, query="what happened", limit=4)
    assert value != sf.DataSource(_SOURCE, query="what happened", limit=3, name="news")
    assert sf.DataSource(_SOURCE, query=sf.REQUEST) == sf.DataSource(_SOURCE, query=sf.REQUEST)


@pytest.mark.parametrize(
    "value",
    [
        sf.DataSource(_SOURCE, query="what happened"),
        sf.DataSource(_SOURCE, query=sf.REQUEST),
        sf.DataSource(_SOURCE, query="it's $5 a\\b", limit=3, name="docs", optional=True),
    ],
    ids=["text", "request", "every-option"],
)
def test_the_text_form_builds_an_equal_value(value: sf.DataSource) -> None:
    """DS-2: eval of the repr builds an equal value."""

    namespace = {"sf": sf, "DataSource": sf.DataSource}

    assert eval(repr(value), namespace) == value  # noqa: S307 - our own repr


def test_the_repr_shows_only_the_options_that_are_set() -> None:
    """DS-2: the repr shows the source, the query, and each option that is not its default."""

    assert repr(sf.DataSource(_SOURCE, query="q")) == "DataSource('syfthub/nasa/news', query='q')"
    assert repr(sf.DataSource(_SOURCE, query=sf.REQUEST)) == (
        "DataSource('syfthub/nasa/news', query=sf.REQUEST)"
    )
    assert repr(sf.DataSource(_SOURCE, query="q", limit=3, name="docs", optional=True)) == (
        "DataSource('syfthub/nasa/news', query='q', limit=3, name='docs', optional=True)"
    )


def test_request_is_one_object_and_the_old_names_are_gone() -> None:
    """DS-2: sf.REQUEST is one object, its repr is sf.REQUEST, and the public names are DataSource
    and REQUEST; SyftHub and INPUT are not names of the package."""

    assert sf.REQUEST is sf.REQUEST
    assert repr(sf.REQUEST) == "sf.REQUEST"
    assert copy.copy(sf.REQUEST) is sf.REQUEST
    assert copy.deepcopy(sf.REQUEST) is sf.REQUEST
    assert pickle.loads(pickle.dumps(sf.REQUEST)) is sf.REQUEST
    assert sf.REQUEST != "$input"
    assert "DataSource" in sf.__all__
    assert "REQUEST" in sf.__all__
    assert "SyftHub" not in sf.__all__
    assert "INPUT" not in sf.__all__
    assert not hasattr(sf, "SyftHub")
    assert not hasattr(sf, "INPUT")


def test_a_second_request_marker_is_refused() -> None:
    """DS-2: only the one object sf.REQUEST is a query marker. A second object of its private
    class is refused, so equal values always give one call."""

    with pytest.raises(TypeError, match="sf.DataSource query"):
        sf.DataSource(_SOURCE, query=cast(Any, type(sf.REQUEST)()))


def test_the_value_holds_no_token_and_no_hub_address() -> None:
    """DS-2: the fields are the source, the query, the limit, the name, the optional flag and the
    explicit name."""

    names = {field.name for field in dataclasses.fields(sf.DataSource)}

    assert names == {"source", "query", "limit", "name", "optional", "_explicit_name"}


@pytest.mark.parametrize(
    ("context", "error", "text"),
    [
        (["syfthub/nasa/news"], TypeError, "context"),
        ([sf.Model("openai/gpt-4o-mini")], TypeError, "context"),
        ("syfthub/nasa/news", TypeError, "context"),
        (sf.DataSource(_SOURCE, query="q"), TypeError, "context"),
        ([], ValueError, "context"),
        ((), ValueError, "context"),
    ],
    ids=["route-string", "model", "text", "one-value", "empty-list", "empty-tuple"],
)
def test_a_wrong_context_raises_when_the_model_is_built(
    context: object, error: type[Exception], text: str
) -> None:
    """SV-12: a context item that is not a sf.DataSource, and an empty context, raise."""

    with pytest.raises(error, match=text):
        sf.Model("openai/gpt-4o-mini", context=cast(Any, context))


def test_an_optional_source_in_a_context_is_refused() -> None:
    """SV-12: optional=True is only for a sf.Fanout member, so a context item cannot have it."""

    with pytest.raises(ValueError, match=OPTIONAL_MEMBERS_ONLY):
        sf.Model("openai/gpt-4o-mini", context=[sf.DataSource(_SOURCE, query="q", optional=True)])


def test_a_model_keeps_its_context_as_a_tuple_and_its_repr_builds_it_again() -> None:
    """DS-2, PD37: the context is a tuple; a Model with no context keeps its repr."""

    source = sf.DataSource(_SOURCE, query=sf.REQUEST)
    model = sf.Model("openai/gpt-4o-mini", prompt="p", context=[source])
    namespace = {"sf": sf, "DataSource": sf.DataSource, "Model": sf.Model}

    assert model.context == (source,)
    assert sf.Model("openai/gpt-4o-mini").context is None
    assert repr(model) == (
        "Model('openai/gpt-4o-mini', prompt='p', "
        "context=[DataSource('syfthub/nasa/news', query=sf.REQUEST)])"
    )
    assert repr(sf.Model("openai/gpt-4o-mini", prompt="p")) == (
        "Model('openai/gpt-4o-mini', prompt='p')"
    )
    assert eval(repr(model), namespace) == model  # noqa: S307 - our own repr
    assert model != sf.Model("openai/gpt-4o-mini", prompt="p")

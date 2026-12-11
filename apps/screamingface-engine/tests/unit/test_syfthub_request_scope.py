"""SR-4: the caller's source credential is read-only and never shows in a log line.

WHY: a scope is logged, printed and repr'd on error paths. A token that reaches any of those
leaks the caller's credential, so the field is frozen like the identity and hidden from repr.
"""

import dataclasses

import pytest

from screamingface_engine.request_scope import RequestScope

TOKEN = "syfthub-pat-SECRET-7f3a"


def test_a_scope_has_no_source_credential_by_default() -> None:
    """SR-4: a scope built without a source credential carries an empty mapping."""
    assert RequestScope(origin="run").source_credentials == {}


def test_the_source_credentials_are_read_only() -> None:
    """SR-4: the mapping cannot be written to, and the field cannot be reassigned."""
    scope = RequestScope(origin="run", source_credentials={"hub.test": TOKEN})

    with pytest.raises(TypeError):
        scope.source_credentials["hub.test"] = "x"  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(scope, "source_credentials", {})


def test_a_later_change_to_the_callers_dict_does_not_reach_the_scope() -> None:
    """SR-4: the scope owns a copy, so the producer's later edits never reach a handler."""
    given = {"hub.test": TOKEN}
    scope = RequestScope(origin="run", source_credentials=given)

    given["hub.test"] = "other"
    given["x.test"] = "y"

    assert dict(scope.source_credentials) == {"hub.test": TOKEN}


def test_the_repr_of_a_scope_does_not_show_the_token() -> None:
    """SR-4: a logged or printed scope shows neither the token nor the field name."""
    scope = RequestScope(origin="run", source_credentials={"hub.test": TOKEN})

    assert TOKEN not in repr(scope)
    assert "source_credentials" not in repr(scope)

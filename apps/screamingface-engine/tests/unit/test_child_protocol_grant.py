"""The RUN_SPEC's prepared input grant: the one per-claim secret a warm child gets, over its pipe.

FEATURE: Unit 6 prepared Router inputs (C14). The worker that bound its claim in the App gets a
grant, and hands it to the run's child in the RUN_SPEC line, never in the environment.
INVARIANT: a spec without a grant is byte for byte what it was, so either side may be older.
INVARIANT: a grant that is not 1 to `MAX_GRANT_CHARS` printable ASCII characters refuses the spec.
INVARIANT: the grant never shows in a spec's repr.
"""

from __future__ import annotations

import json

import pytest

from screamingface_engine import child_protocol as cp
from screamingface_engine.runs.prepared_grant import MAX_GRANT_CHARS

ENV = {"URL4_CLOUD_TOPIC": "t1"}
GRANT = "v1.eyJhIjoxfQ.0123abcd"


def test_a_spec_without_a_grant_is_unchanged() -> None:
    line = cp.encode_spec(ENV, io_concurrency=4)

    assert json.loads(line) == {"spec_version": "2", "env": ENV, "io_concurrency": 4}
    assert cp.decode_spec(line).grant is None


def test_a_grant_round_trips() -> None:
    spec = cp.decode_spec(cp.encode_spec(ENV, io_concurrency=4, grant=GRANT))

    assert (spec.env, spec.io_concurrency, spec.grant) == (ENV, 4, GRANT)


def test_the_grant_is_not_in_the_repr() -> None:
    spec = cp.decode_spec(cp.encode_spec(ENV, io_concurrency=4, grant=GRANT))

    assert GRANT not in repr(spec)
    assert GRANT not in str(spec)


def test_the_limit_is_the_grant_keys_own() -> None:
    assert cp.MAX_GRANT_CHARS == MAX_GRANT_CHARS


@pytest.mark.parametrize(
    "grant",
    [None, "", 7, ["g"], "x" * (MAX_GRANT_CHARS + 1), "v1.\u00e9.ab", "v1.a b.ab", "v1.a\n.ab"],
)
def test_a_malformed_grant_refuses_the_spec(grant: object) -> None:
    body = {"spec_version": "2", "env": ENV, "io_concurrency": 4, "grant": grant}
    line = json.dumps(body).encode() + b"\n"

    with pytest.raises(cp.SpecError) as refused:
        cp.decode_spec(line)

    assert refused.value.code == "spec_malformed"


def test_a_grant_at_the_limit_is_kept() -> None:
    grant = "v" * MAX_GRANT_CHARS

    assert cp.decode_spec(cp.encode_spec(ENV, io_concurrency=1, grant=grant)).grant == grant

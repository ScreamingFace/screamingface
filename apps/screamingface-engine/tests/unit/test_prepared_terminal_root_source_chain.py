"""The App's terminal of a prepared root GET ends the run for a root-bound reader (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. Over the deployed path (the route, a worker, the warm
child, the outcome writer), the child's frames reach the subject and the App appends the run's
one terminal. A reader binds the run's root from its `started` frame and ends the run only on a
`Terminated` from that same source (OME-1607); a terminal from any other source leaves it
waiting for ever.
STORY: as a client reading a prepared Router run by its root, I see the run end with the
terminal the App appended.

INVARIANT: the App's terminal has the source of exactly one `started` frame on the subject, the
run's root, `source_for(topic, RUN_ROOT_NODE)`.
Needs PostgreSQL (`URL4_CLOUD_TEST_PG=1`) and a broker (`URL4_CLOUD_TEST_NATS_URL`).
"""

from __future__ import annotations

from orm_cache_support import orm_cache_cleared
from prepared_claim_support import WORKER
from prepared_input_support import POSTGRES, world
from run_registry_support import postgres_server
from test_prepared_get_full_chain import _Chain, _terminals, chain
from test_prepared_input_round_trip import app, claims, nc
from test_topic_claims_contract import NO_BROKER

from screamingface_engine.subjects import RUN_ROOT_NODE
from url4.streaming.protocol import StartedEvent, TerminatedEvent, source_for

pytestmark = [*POSTGRES, NO_BROKER]
__all__ = ["app", "chain", "claims", "nc", "orm_cache_cleared", "postgres_server", "world"]


async def test_the_apps_terminal_comes_from_the_source_the_runs_root_started_under(
    chain: _Chain,
) -> None:
    envelope = await chain.start()
    await chain.deliver(envelope, WORKER)
    ran = await chain.frames()
    assert ran != [] and _terminals(ran) == [], "the child's frames, and no terminal of its own"

    await chain.settled(1)

    *frames, last = await chain.frames()
    assert frames == ran
    assert isinstance(last, TerminatedEvent)
    assert (last.data.status, last.data.error) == ("succeeded", None)
    # The reader's rule: the root is the `started` frame of the run's root node, and only a
    # terminal from its source ends the run.
    roots = [
        frame for frame in ran if isinstance(frame, StartedEvent) and frame.source == last.source
    ]
    assert len(roots) == 1, "the terminal's source is the source of exactly one started frame"
    assert last.source == source_for(chain.topic, RUN_ROOT_NODE)

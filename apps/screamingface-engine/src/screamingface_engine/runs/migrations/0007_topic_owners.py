"""Which execution kind owns each root topic: ordinary or prepared, PostgreSQL only.

FEATURE: Unit 6 prepared Router inputs (C14: a root topic starts one kind of run, never both).
Two Apps can each see an empty queue tail for a topic, so neither the queue nor a stream frame
can tell an ordinary start from a prepared one; the first committed claim here does
(`runs.topic_owners`).
WHY beside the frozen schema, not in it: the qualified 0005 schema keeps its bytes and its catalog,
and 0006 is merged and recorded; `public`, because every reset of the Runs database drops exactly
the C14 schema and `public`.
WHY no foreign key: an owner outlives the topic's decision and marker rows, which their own sweeps
delete; and with no reference, creating the table locks no existing table.
INVARIANT: one transaction. `SET LOCAL` bounds any lock wait to 3 s. A failure leaves neither the
table nor the record; the next migrate applies it whole.
INVARIANT (recorder recovery): the executor records a migration after its transaction commits, so
a crash between the two leaves this table with no record. A rerun that finds a relation of the
table's name accepts it, keeping its rows, and records it only when it is an ordinary permanent
table with exactly the columns, constraints and indexes created here; anything else refuses, with
nothing recorded, for an operator to repair. WHY no more than that: the case is a crash after this
migration's own commit; out-of-band schema changes (triggers, rules, row security, inheritance,
collations, defaults) are assumed absent, not checked.
WHY no reverse: a rollback keeps the expanded database and runs the previous Engine on it, which
never reads this table; see the operational fences in `Settings.prepared_input_fleet_enabled`.
"""

from __future__ import annotations

from typing import Any, Final

from tortoise import migrations
from tortoise.migrations import operations as ops
from tortoise.migrations.schema_editor.base import BaseSchemaEditor
from tortoise.migrations.schema_generator.state_apps import StateApps

LOCK_TIMEOUT: Final = "SET LOCAL lock_timeout = '3000ms'"
# WHY every row 'infinity' for now: no bound on how long a topic must stay owned is proved yet
# (capability expiry, duplicate windows, redelivery, repair and late publication all count), and
# the partial index keeps a future finite-retention sweep off the rows kept for good.
TOPIC_OWNERS: Final = """
CREATE TABLE public.c14_topic_owners (
    topic TEXT NOT NULL,
    kind TEXT NOT NULL,
    retain_until TIMESTAMPTZ NOT NULL,
    CONSTRAINT c14_topic_owners_pkey PRIMARY KEY (topic),
    CONSTRAINT c14_topic_owners_kind CHECK (kind IN ('ordinary', 'prepared'))
);
CREATE INDEX c14_topic_owners_retain_until ON public.c14_topic_owners (retain_until)
    WHERE retain_until < 'infinity';
"""

# The catalog of exactly that table, as PostgreSQL reports it, each list in the order read below.
_COLUMNS: Final = (
    "topic text NO",
    "kind text NO",
    "retain_until timestamp with time zone NO",
)
_CONSTRAINTS: Final = (
    "c14_topic_owners_kind CHECK ((kind = ANY (ARRAY['ordinary'::text, 'prepared'::text])))",
    "c14_topic_owners_pkey PRIMARY KEY (topic)",
)
_INDEXES: Final = (
    "CREATE UNIQUE INDEX c14_topic_owners_pkey ON public.c14_topic_owners USING btree (topic)",
    "CREATE INDEX c14_topic_owners_retain_until ON public.c14_topic_owners USING btree "
    "(retain_until) WHERE (retain_until < 'infinity'::timestamp with time zone)",
)
# WHY persistence too: an unlogged table matches every shape below, yet a crash empties it and a
# standby never receives its rows, so a recorded 0007 could outlive every owner it held.
_KIND: Final = (
    "SELECT relkind::text AS relkind, relpersistence::text AS persistence FROM pg_class "
    "WHERE oid = to_regclass('public.c14_topic_owners')"
)
# An ordinary table ('r'), permanent ('p'): crash-safe and replicated, like the one created here.
_DURABLE_TABLE: Final = {"relkind": "r", "persistence": "p"}
_COLUMN_SHAPES: Final = (
    "SELECT column_name || ' ' || data_type || ' ' || is_nullable AS shape "
    "FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = 'c14_topic_owners' ORDER BY ordinal_position"
)
_CONSTRAINT_SHAPES: Final = (
    "SELECT conname || ' ' || pg_get_constraintdef(oid) AS shape FROM pg_constraint "
    "WHERE conrelid = to_regclass('public.c14_topic_owners') ORDER BY conname"
)
_INDEX_SHAPES: Final = (
    "SELECT indexdef AS shape FROM pg_indexes "
    "WHERE schemaname = 'public' AND tablename = 'c14_topic_owners' ORDER BY indexname"
)


async def create_topic_owners(apps: StateApps, schema_editor: BaseSchemaEditor) -> None:
    if schema_editor.DIALECT != "postgres":
        return
    client = schema_editor.client
    await client.execute_script(LOCK_TIMEOUT)
    found = await client.execute_query_dict(_KIND)
    if not found:
        await client.execute_script(TOPIC_OWNERS)
        return
    if found[0] != _DURABLE_TABLE or not await _exact(client):
        raise RuntimeError(
            "public.c14_topic_owners exists but is not the table 0007 creates; repair or drop "
            "it by hand, then migrate again"
        )


async def _exact(client: Any) -> bool:
    """Whether the existing table is exactly the one `TOPIC_OWNERS` creates."""

    async def shapes(query: str) -> tuple[str, ...]:
        return tuple(row["shape"] for row in await client.execute_query_dict(query))

    return (
        await shapes(_COLUMN_SHAPES) == _COLUMNS
        and await shapes(_CONSTRAINT_SHAPES) == _CONSTRAINTS
        and await shapes(_INDEX_SHAPES) == _INDEXES
    )


class Migration(migrations.Migration):
    dependencies = [("runs", "0006_marker_callers")]

    operations = [ops.RunPython(create_topic_owners)]

"""Who stopped each unused-topic marker: the caller a marker is charged to, PostgreSQL only.

FEATURE: Unit 6 prepared Router inputs (C14 gate 3: verified caller isolation). The frozen 0005
decision table keeps no caller on a marker row (its CHECK forbids one), so the per-caller marker
bound needs this table beside it.
WHY beside the frozen schema, not in it: the qualified schema keeps its bytes and its catalog;
and `public`, because every reset of the Runs database drops exactly the C14 schema and `public`.
WHY keyed by the decision row with ON DELETE CASCADE: whichever Engine deletes a spent marker,
its attribution goes in the same statement, so no count can drift; a decision id is an identity,
never reused.
INVARIANT: one transaction. `SET LOCAL` bounds the lock wait to 3 s: adding the foreign key takes a
share row exclusive lock on the decision table, which every decision write conflicts with. A
refusal leaves neither the table nor the record; the next migrate applies it whole.
WHY no reverse: a rollback keeps the expanded database and runs the previous Engine on it. That
Engine writes markers with no attribution (counted by the global cap only) and its sweep deletes
them with any attribution they have.
"""

from __future__ import annotations

from tortoise import migrations
from tortoise.migrations import operations as ops
from tortoise.migrations.schema_editor.base import BaseSchemaEditor
from tortoise.migrations.schema_generator.state_apps import StateApps

LOCK_TIMEOUT = "SET LOCAL lock_timeout = '3000ms'"
MARKER_CALLERS = """
CREATE TABLE public.c14_marker_callers (
    decision_id BIGINT NOT NULL,
    caller TEXT NOT NULL,
    CONSTRAINT c14_marker_callers_pkey PRIMARY KEY (decision_id),
    CONSTRAINT c14_marker_callers_marker FOREIGN KEY (decision_id)
        REFERENCES c14_g4_candidate_v2.admission_decisions (decision_id) ON DELETE CASCADE
);
CREATE INDEX c14_marker_callers_caller ON public.c14_marker_callers (caller);
"""


async def create_marker_callers(apps: StateApps, schema_editor: BaseSchemaEditor) -> None:
    if schema_editor.DIALECT != "postgres":
        return
    await schema_editor.client.execute_script(LOCK_TIMEOUT)
    await schema_editor.client.execute_script(MARKER_CALLERS)


class Migration(migrations.Migration):
    dependencies = [("runs", "0005_prepared_input_authority")]

    operations = [ops.RunPython(create_marker_callers)]

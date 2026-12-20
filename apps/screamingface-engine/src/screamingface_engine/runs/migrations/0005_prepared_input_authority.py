"""The C14 prepared Router input authority: PostgreSQL only, and landing activates nothing.

FEATURE: Unit 6 prepared Router inputs (C14).
WHY frozen SQL, not model operations: the schema is the one qualification ran, pinned by digest
(schema, writers, and the two joined by a newline). Each file is checked against its digest
before it runs, so a changed byte cannot ship a different, unqualified schema.
WHY PostgreSQL only: prepared inputs are a hosted authority. A local SQLite Engine records this
migration and creates nothing, so no table exists that nothing may use.
INVARIANT: one transaction. The executor runs a PostgreSQL migration in one, so `SET LOCAL` bounds
every lock wait to 3 s (the `runs` foreign key locks `public.runs`), and a refusal leaves neither
an object nor a record behind; the next migrate applies it whole.
WHY no reverse: a rollback keeps the expanded database and runs the previous Engine on it (C14);
nothing before this migration reads or writes this schema.
"""

from __future__ import annotations

import hashlib
from importlib.resources import files

from tortoise import migrations
from tortoise.migrations import operations as ops
from tortoise.migrations.schema_editor.base import BaseSchemaEditor
from tortoise.migrations.schema_generator.state_apps import StateApps

SCHEMA_FILE = "c14_g4_candidate_v2_schema.sql"
WRITERS_FILE = "c14_g4_candidate_v2_writers.sql"
SCHEMA_SHA256 = "1cec05628d0e347f451ff8fc2b3d8a0e0587b01db0c13d482d56c55db2df0d56"
WRITERS_SHA256 = "98e18f9616a7ff147757521fae526f16e8bf1d1b9950c2d1d281541d4071625f"
LOCK_TIMEOUT = "SET LOCAL lock_timeout = '3000ms'"


def frozen_sql(name: str, sha256: str) -> str:
    """The packaged SQL file ``name``, only when its bytes have the digest ``sha256``."""
    raw = files("screamingface_engine.runs.migrations").joinpath("sql", name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise RuntimeError(f"{name} is not the qualified SQL (expected sha256 {sha256})")
    return raw.decode("ascii")


async def create_prepared_input_authority(apps: StateApps, schema_editor: BaseSchemaEditor) -> None:
    if schema_editor.DIALECT != "postgres":
        return
    # WHY both files read before the first statement: a bad file refuses with nothing run.
    schema = frozen_sql(SCHEMA_FILE, SCHEMA_SHA256)
    writers = frozen_sql(WRITERS_FILE, WRITERS_SHA256)
    await schema_editor.client.execute_script(LOCK_TIMEOUT)
    await schema_editor.client.execute_script(schema)
    await schema_editor.client.execute_script(writers)


class Migration(migrations.Migration):
    dependencies = [("runs", "0004_run_source_credentials")]

    operations = [ops.RunPython(create_prepared_input_authority)]

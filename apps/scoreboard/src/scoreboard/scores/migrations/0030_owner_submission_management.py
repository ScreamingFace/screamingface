"""OME-1728 — owner withdrawal, the released recipe identity and the variant note.

Reverse: refused while a withdrawn score exists, because dropping `withdrawn_at` would publish
it again. Refused while a variant note exists, unless the operator sets `NOTES_OVERRIDE=1` to drop
the notes on purpose. On SQLite the reverse keeps the nullable columns (`AddNullableField`).
"""

import os
from typing import Any

from tortoise import fields, migrations
from tortoise.migrations import operations as ops

NOTES_OVERRIDE = "SCOREBOARD_0030_DROP_VARIANT_NOTES"


# WHY explicit: `AddField` does not create the index `db_index=True` declares, so a migrated
# database would scan `scores` on every verified insert (`_check_historical_withdrawals`).
RELEASED_HASH_INDEX = "idx_scores_released_content_hash"


class MigrationRefused(RuntimeError):
    """Reversing 0030 would lose data the operator has not agreed to lose."""


def _is_sqlite(state_editor: Any) -> bool:
    return state_editor.client.capabilities.dialect == "sqlite"


class AddNullableField(ops.AddField):
    """An `AddField` whose reverse keeps the column on SQLite.

    WHY: SQLite drops a column by rebuilding the table, and dropping the old `scores` table
    cascades deletes to every child table (idempotency keys, metadata events, reproductions,
    HubSpot records). The columns are nullable, so leaving one behind is harmless. The forward
    step skips a column that is already there, so the migration can be applied again.
    """

    async def database_forward(
        self, app_label: str, old_state: Any, new_state: Any, state_editor: Any = None
    ) -> None:
        if state_editor is not None and _is_sqlite(state_editor):
            model = new_state.apps.get_model(f"{app_label}.{self.model_name}")
            columns = await state_editor.client.execute_query_dict(
                "SELECT name FROM pragma_table_info(?)", [model._meta.db_table]
            )
            if self.name in {row["name"] for row in columns}:
                return
        await super().database_forward(app_label, old_state, new_state, state_editor)

    async def database_backward(
        self, app_label: str, old_state: Any, new_state: Any, state_editor: Any = None
    ) -> None:
        if state_editor is not None and _is_sqlite(state_editor):
            return
        await super().database_backward(app_label, old_state, new_state, state_editor)


async def refuse_loss_of_owner_data(apps: Any, schema_editor: Any) -> None:
    db = schema_editor.client
    if db.capabilities.dialect == "postgres":
        # Hold off withdrawals and note edits until the same transaction drops the columns.
        await db.execute_query('LOCK TABLE "scores" IN ACCESS EXCLUSIVE MODE')
    if await db.execute_query_dict(
        'SELECT 1 FROM "scores" WHERE "withdrawn_at" IS NOT NULL LIMIT 1'
    ):
        raise MigrationRefused("Cannot reverse migration 0030 while withdrawn scores exist.")
    # The edit history keeps a cleared note's text, so it counts as a stored note too.
    if not await db.execute_query_dict(
        'SELECT 1 FROM "scores" WHERE "variant_note" IS NOT NULL '
        'UNION ALL SELECT 1 FROM "score_metadata_events" '
        'WHERE "old_variant_note" IS NOT NULL OR "new_variant_note" IS NOT NULL LIMIT 1'
    ):
        return
    if os.environ.get(NOTES_OVERRIDE) != "1":
        raise MigrationRefused(
            "Cannot reverse migration 0030 while variant notes exist. "
            f"Set {NOTES_OVERRIDE}=1 to drop them."
        )
    if _is_sqlite(schema_editor):
        # The columns stay on SQLite, so the agreed drop is done by clearing the values.
        await db.execute_query('UPDATE "scores" SET "variant_note" = NULL')
        await db.execute_query(
            'UPDATE "score_metadata_events" '
            'SET "old_variant_note" = NULL, "new_variant_note" = NULL'
        )


class Migration(migrations.Migration):
    dependencies = [("models", "0029_benchmark_overview")]
    initial = False
    operations = [
        AddNullableField(
            model_name="Score", name="withdrawn_at", field=fields.DatetimeField(null=True)
        ),
        AddNullableField(
            model_name="Score",
            name="variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        AddNullableField(
            model_name="Score",
            name="released_content_hash",
            field=fields.CharField(max_length=64, null=True, db_index=True),
        ),
        ops.RunSQL(
            f'CREATE INDEX IF NOT EXISTS "{RELEASED_HASH_INDEX}" '
            'ON "scores" ("released_content_hash")',
            reverse_sql=f'DROP INDEX IF EXISTS "{RELEASED_HASH_INDEX}"',
        ),
        AddNullableField(
            model_name="ScoreMetadataEvent",
            name="old_variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        AddNullableField(
            model_name="ScoreMetadataEvent",
            name="new_variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        # Reverse operations run in reverse order. Check before the first column drop.
        ops.RunPython(ops.RunPython.noop, reverse_code=refuse_loss_of_owner_data),
    ]

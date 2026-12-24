from typing import Any

from tortoise import fields, migrations
from tortoise.migrations import operations as ops


async def refuse_loss_of_withdrawals(apps: Any, schema_editor: Any) -> None:
    db = schema_editor.client
    if db.capabilities.dialect == "postgres":
        # Hold off withdrawals until the same transaction drops the columns or refuses.
        await db.execute_query('LOCK TABLE "scores" IN ACCESS EXCLUSIVE MODE')
    if await db.execute_query_dict(
        'SELECT 1 FROM "scores" WHERE "withdrawn_at" IS NOT NULL LIMIT 1'
    ):
        raise RuntimeError("Cannot reverse migration 0030 while withdrawn scores exist.")


class Migration(migrations.Migration):
    dependencies = [("models", "0029_benchmark_overview")]
    initial = False
    operations = [
        ops.AddField(
            model_name="Score", name="withdrawn_at", field=fields.DatetimeField(null=True)
        ),
        ops.AddField(
            model_name="Score",
            name="variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        ops.AddField(
            model_name="Score",
            name="released_content_hash",
            field=fields.CharField(max_length=64, null=True, db_index=True),
        ),
        ops.AddField(
            model_name="ScoreMetadataEvent",
            name="old_variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        ops.AddField(
            model_name="ScoreMetadataEvent",
            name="new_variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        # Reverse operations run in reverse order. Check before the first column drop.
        ops.RunPython(ops.RunPython.noop, reverse_code=refuse_loss_of_withdrawals),
    ]

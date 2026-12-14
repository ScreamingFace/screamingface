from tortoise import fields, migrations
from tortoise.migrations import operations as ops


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
            model_name="ScoreMetadataEvent",
            name="old_variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
        ops.AddField(
            model_name="ScoreMetadataEvent",
            name="new_variant_note",
            field=fields.CharField(max_length=160, null=True),
        ),
    ]

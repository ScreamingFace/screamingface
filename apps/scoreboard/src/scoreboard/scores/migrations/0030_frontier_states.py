from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0029_benchmark_overview")]

    initial = False

    operations = [
        ops.CreateModel(
            name="FrontierState",
            fields=[
                (
                    "id",
                    fields.IntField(generated=True, primary_key=True, unique=True, db_index=True),
                ),
                ("valid_from", fields.DatetimeField(auto_now=False, auto_now_add=False)),
                ("cost", fields.DecimalField(null=True, max_digits=13, decimal_places=6)),
                ("had_models", fields.BooleanField()),
                (
                    "score",
                    fields.ForeignKeyField(
                        "models.Score",
                        source_field="score_id",
                        db_index=True,
                        db_constraint=True,
                        to_field="id",
                        related_name=False,
                        on_delete=OnDelete.CASCADE,
                    ),
                ),
            ],
            options={
                "table": "frontier_states",
                "app": "models",
                "pk_attr": "id",
                "table_description": "Frontier inputs before a replay.",
            },
            bases=["BaseFrontierState"],
        ),
    ]

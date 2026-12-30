from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0029_benchmark_overview")]
    initial = False

    # OME-1442: nullable additions, no backfill. Old pods ignore them; existing costs stay intact.
    operations = [
        ops.AddField(
            model_name="Score",
            name=name,
            field=fields.DecimalField(max_digits=12, decimal_places=6, null=True),
        )
        for name in (
            "claimed_run_cost_usd",
            "claimed_cache_saved_cost_usd",
            "claimed_cache_saved_cost_archive_usd",
        )
    ]

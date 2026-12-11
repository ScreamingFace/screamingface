from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("runs", "0003_detached_run")]

    operations = [
        ops.AddField(
            model_name="Run",
            name="source_credentials",
            field=fields.TextField(null=True),
        ),
    ]

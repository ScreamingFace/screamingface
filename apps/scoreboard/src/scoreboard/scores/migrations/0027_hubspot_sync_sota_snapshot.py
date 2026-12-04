# FEATURE: OME-1991 — what rule B saw when a SOTA verdict had to wait, so a later run decides it
# against that board and not the board as it is then (#2074 review). Nullable, no data.
import functools
from json import dumps, loads

from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0026_hubspot_sync"), ("models", "0026_score_graded_questions")]

    initial = False

    operations = [
        ops.AddField(
            model_name="HubSpotSyncRecord",
            name="sota_snapshot",
            field=fields.JSONField(
                null=True, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads
            ),
        ),
    ]

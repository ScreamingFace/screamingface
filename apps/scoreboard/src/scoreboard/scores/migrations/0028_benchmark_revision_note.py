from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [
        ("models", "0027_hubspot_sync_sota_snapshot"),
    ]

    initial = False

    # FEATURE: OME-2001 — each revision's note: one short line the Engine serves saying what
    # changed in that revision and whether scores still compare.
    #
    # WHY nullable and deliberately NOT backfilled: the notes arrive from the Engine on the next
    # deploy, and NULL means "no note". A backfill here would put words in front of readers that
    # no author wrote.
    #
    # WHY 500 characters: a safety bound on stored text. The Engine refuses a note over 120, so
    # this only keeps another service's text from growing without limit.
    #
    # AIDEV-NOTE: SAFE for a rolling multi-replica rollout: an in-place ADD COLUMN on SQLite and
    # PostgreSQL, old pods ignore the new column, and every existing value is NULL.
    operations = [
        ops.AddField(
            model_name="BenchmarkRevision",
            name="note",
            field=fields.CharField(null=True, max_length=500),
        ),
    ]

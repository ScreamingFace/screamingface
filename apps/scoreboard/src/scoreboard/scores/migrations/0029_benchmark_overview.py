from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [
        ("models", "0028_benchmark_revision_note"),
    ]

    initial = False

    # FEATURE: OME-2159 — the Benchmark Overview: the reader-facing account of a Benchmark
    # (summary, sections, and an optional caveat, facts, answer format and canary), copied from
    # the Engine catalogue at seed time.
    #
    # WHY nullable and deliberately NOT backfilled: the block is Engine-owned, exactly like
    # `provenance` (0018). NULL means "the Engine published none", and the API serves null so a
    # page shows the plain description. The next seed after this deploy fills every Benchmark
    # that declares a block; a backfill here would put words in front of readers that no author
    # wrote.
    #
    # WHY one JSON column: this board is a copy, not an authority; nothing queries a section
    # title; a part the Engine adds later needs no migration here.
    #
    # AIDEV-NOTE: SAFE for a rolling multi-replica rollout: an in-place ADD COLUMN on SQLite and
    # PostgreSQL, old pods ignore the new column, and every existing value is NULL.
    operations = [
        ops.AddField(
            model_name="Benchmark",
            name="overview",
            field=fields.JSONField(null=True),
        ),
    ]

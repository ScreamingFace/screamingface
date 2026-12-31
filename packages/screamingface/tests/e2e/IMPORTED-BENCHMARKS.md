# Imported Benchmarks: the two score locks (OME-1243)

The five steps are in [`README.md`](README.md); this page holds the exact commands for these two.

`inspect-paws` (free text) and `inspect-commonsense_qa` (multiple choice) are at step ②: the
lane skips them until the owner records them. One model, 50 Cases each, no judge calls
(about 100 model calls in all). The Candidate is `fixtures/candidates/ministral-3b.model.json`.

Step ③, owner, paid. Prepare the two bundles once (no token needed):

```sh
cd apps/screamingface-engine
for b in inspect-paws inspect-commonsense_qa; do
  uv run --extra benchmarks python -m screamingface_engine.benchmarks.prepare \
    --root ~/.screamingface/benchmark-assets --bundle "$b"
done
```

Then run each Benchmark once through a stack whose gateway has the request cache on
(Postgres, see step ③ in the README), and keep both reports:

```python
import screamingface as sf

for board in ("inspect-paws", "inspect-commonsense_qa"):
    report = sf.evaluate(
        sf.Model("openrouter/mistralai/ministral-3b-2512"), benchmark=board, limit=50
    )
    report.export(f"{board}.report.json")
```

Dump the cache table of that gateway's database (one dump serves both Benchmarks):

```sh
pg_dump --data-only --table=request_cache_entries "$AIGATEWAY_DATABASE_URL" | gzip > cache-dump.sql.gz
```

Step ④, dev, free (docker, no keys):

```sh
cd packages/screamingface
for b in inspect-paws inspect-commonsense_qa; do
  just e2e-bless-fresh "$b" cache-dump.sql.gz "$b.report.json" \
    tests/e2e/fixtures/candidates/ministral-3b.model.json --limit 50
done
```

CI prepares each of the two bundles only after its golden is committed.

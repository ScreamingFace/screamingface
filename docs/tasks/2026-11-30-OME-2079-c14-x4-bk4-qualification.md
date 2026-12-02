---
id: OME-2079
linear_url: https://linear.app/openmined/issue/OME-2079/qualify-c14-postgresql-authority-holds-under-faults
status: Done
type: task
priority: urgent
labels: [screamingface-engine, agentic, autonomous, task]
parent: OME-1306
created: 2026-11-30
closed: 2026-12-01
---

# Qualify C14 PostgreSQL authority holds under faults

Exercise prepared inputs, atomic acceptance and holds, physical quota accounting, claim fencing,
and logical restore with journal replay on a disposable PostgreSQL 16.16 database. The suite
uses fault schedules and negative controls to verify the local qualification harness.

Ledger: `docs/work/2026-11-30-c14-x4-bk4-qualification.md`.
Branch: `OME-2079-c14-x4-postgresql-qualification-v2`.
Linear branch suggestion: `dmitrystebukov/ome-2079-qualify-c14-postgresql-authority`.

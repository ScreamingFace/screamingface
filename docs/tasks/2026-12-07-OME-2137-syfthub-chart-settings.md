---
id: OME-2137
linear_url: https://linear.app/openmined/issue/OME-2137/add-chart-settings-for-the-syfthub-route
status: backlog
type: task
priority: low
labels: [screamingface-engine, agentic, autonomous, task]
parent: OME-2134
created: 2026-12-07
closed:
---

# Add chart settings for the SyftHub route

The Engine chart gets two values: the Hub address and the address of the one Space the route may query. They reach the runner pods only. With no values, the rendered chart is unchanged and the route answers "not configured".

**Done when** the chart renders both settings, and a walkthrough on the local kind cluster shows a query going through.

- Parent epic: `OME-2134` (proposed on 2026-12-07 with the owner's consent; scope approval by Irina and Kevin is pending).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md`
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md`
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`

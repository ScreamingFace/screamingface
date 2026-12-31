---
id: OME-2168
linear_url: https://linear.app/openmined/issue/OME-2168/add-dual-cost-current-full-and-avg-latency-per-case-to-the-live
status: Done
type: task
priority: high
labels: [client-sf, agentic, design-session]
parent: OME-2163
created: 2026-12-09
closed: 2026-12-21
---

# Add dual cost (current + full) and avg latency per case to the live evaluation table

The live table of `sf.evaluate` gains a Full cost column between Cost and Cache hit: actual spend
plus the provider-priced cache saving, from `full_cost_usd` in `_ui/candidate_figures.py`, which
OME-2169 reuses. Cost, the Status cell and the header receipt are unchanged.

Average latency per case is dropped: the Engine returns Fanout member and synthesis records empty
(OME-2224).

Ledger: `docs/work/2026-12-17-live-table-full-cost-and-latency.md`.
Spec: `docs/spec/2026-12-17-live-table-full-cost-and-latency.md`. Plan: `docs/plan/2026-12-17-live-table-full-cost-and-latency.md`.
Branch: `callis/ome-2168-add-dual-cost-current-full-and-avg-latency`.

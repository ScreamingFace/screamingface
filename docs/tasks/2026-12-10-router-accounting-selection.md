---
id: OME-2184
linear_url: https://linear.app/openmined/issue/OME-2184/omit-proven-unopened-router-calls-from-sdk-report-accounting
status: in_review
type: bug
priority: high
labels: [client-sf, agentic, autonomous]
parent: OME-1306
created: 2026-12-10
closed:
---

# Omit proven-unopened Router calls from SDK report accounting

In completed standalone Router reports, omit only missing operation rows that checked root topology
and retained decision evidence prove never opened. Preserve unknown accounting for selected failed,
missing or unmeasured calls and for old, malformed, duplicate or mismatched evidence.

The change is limited to the SDK's derived accounting view. Report bytes, public SDK types, URL4,
Engine behavior, root usage, answers, trace, member projections and operation order remain unchanged.

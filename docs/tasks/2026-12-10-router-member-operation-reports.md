---
id: OME-2181
linear_url: https://linear.app/openmined/issue/OME-2181/record-executed-standalone-router-members-in-engine-reports
status: in_review
type: bug
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: 2026-12-10
closed:
---

# Record executed standalone Router members in Engine reports

Include each selected Router subset member with a recorded call under its own operation ID. Keep the member's output, finish reason, and captured accounting. Unselected members remain absent, ordinary member iterations are unchanged, and the stored result schema stays the same.

---
id: "OME-2185"
linear_url: "https://linear.app/openmined/issue/OME-2185/retain-failed-standalone-router-case-evidence-in-engine-reports"
status: in_review
type: bug
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: "2026-12-10"
closed:
---

# Retain failed standalone Router Case evidence in Engine reports

Retain the completed Router decision and recorded operation outputs when its
JOIN raises the exception that ends a benchmark Case or Attempt. Preserve the
original failure code and message, including the existing error for a provider
refusal without a model outcome.

An absorbed optional failure or a later same-code error must not attach the
Router record. Keep the results of recorded subset members and omit unopened
members.

---
id: OME-2224
linear_url: https://linear.app/openmined/issue/OME-2224/fill-fanout-member-and-synthesis-operation-records-in-engine-candidate
status: Triage
type: bug
priority: none
labels: [bug, screamingface-engine, agentic]
parent:
created: 2026-12-21
closed:
---

# Fill Fanout member and synthesis operation records in Engine candidate results

For `Fanout([deepseek, kimi, gpt]) >> Synthesize(deepseek)` on draco-3pass, every Case's result
has empty records for `op_model_1` (the deepseek member call) and `op_synthesis_1` (synthesis):
no output, no accounting, no `provider_latency_ms`. The calls run and are billed; their spend is
in the Candidate's total cost. Found while building OME-2168.

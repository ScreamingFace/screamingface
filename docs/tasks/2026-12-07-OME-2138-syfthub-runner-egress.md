---
id: OME-2138
linear_url: https://linear.app/openmined/issue/OME-2138/let-hosted-runner-pods-reach-the-syfthub-hub-and-the-configured-space
status: backlog
type: task
priority: low
labels: [screamingface-engine, human, design-session]
parent: OME-2134
created: 2026-12-07
closed:
---

# Let hosted runner pods reach the SyftHub Hub and the configured Space

Runner pods in the hosted namespaces may reach only the gateway, the queue and storage. The `/syfthub` route needs two more destinations: the Hub and the one configured Space.

A NetworkPolicy matches IP addresses, not host names, so this needs a choice: an egress proxy, a host-name policy, or fixed IP ranges.

**Done when** a hosted run can query a Syft source on dev, and no other outside host is reachable from a runner.

- Parent epic: `OME-2134` (proposed on 2026-12-07 with the owner's consent; scope approval by Irina and Kevin is pending).
- Infra work in the infrastructure repository. No code in this repository.

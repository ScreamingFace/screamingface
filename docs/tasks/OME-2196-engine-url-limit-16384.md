---
id: OME-2196
linear_url: https://linear.app/openmined/issue/OME-2196/double-the-engine-url-limit-to-16384-bytes
status: In Progress
type: task
priority: high
labels: []
parent:
created: 2026-12-16
closed:
---

# Double the Engine URL limit to 16,384 bytes

Increase the Engine's application-level URL limit from 8,192 to 16,384 bytes while retaining GET
requests for URL4 execution. The current limit restricts complex routing and ensembling recipes,
including ZeroBench's five-attempt configuration.

The change moves every Engine URL limit to 16,384 bytes: the root request target of `GET /?q=`
(`MAX_ROOT_TARGET_BYTES`, C16) and the direct mounts (`MAX_DIRECT_TARGET_BYTES`: `/classify`,
`/route-answer`, each model mount). The Client SDK's copies for its local checks move with them
(`ROOT_TARGET_LIMIT_BYTES`, `REQUEST_LIMIT_BYTES`).

The ticket was filed from the Slack thread by the Linear agent, with no component label and no
parent epic; both are owner actions in Linear.

Ledger: `docs/work/2026-12-17-engine-url-limit-16384.md`.
Branch: `OME-2196-engine-url-limit-16384`.

---
id: OME-2160
linear_url: https://linear.app/openmined/issue/OME-2160/return-the-models-reasoning-text-in-chat-replies
status: done
type: feature
priority: medium
labels: [client-sf, agentic, autonomous]
parent: OME-1297
created: 2026-12-09
closed: 2026-12-09
---

# Return the model's reasoning text in chat replies

A chat reply returns the reasoning text of its Final Step as `message.reasoning`, `null` when
there is none, in the plain and the streamed reply. The SDK exposes it as
`ChatMessage.reasoning`. Only the Final Step's reasoning comes back: a reducer answer, a Gate or
Router answer without tools, a shared call, a refusal or an abstention gives none. Reasoning a
client echoes back is dropped before the provider call. A text over 1 MiB keeps its first and last 512 KiB
around a marker naming the bytes cut. The reasoning collector lives only for the chat turn. A reply whose answer and reasoning together are over 512 KiB is kept in the Engine's result store, as a long answer is, and deleted after 48 hours by default. Reasoning is never stored in a Benchmark record or written to a log.

Ledger: `docs/work/2026-12-09-chat-reply-reasoning.md`. Closed on merge.

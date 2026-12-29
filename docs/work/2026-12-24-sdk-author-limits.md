---
ticket: OME-1139
stack: screamingface
status: in_progress
started: 2026-12-24
finished:
---

# SDK author limits

Match the Scoreboard’s distinct-author and serialized-byte limits in the shared SDK validator. Regression checks use mixed-case duplicates and multibyte addresses to verify the exact outgoing payload and the 4096-byte boundary.

The sync and async submit and edit paths share the updated validator. The owner approved changing the existing rejection case to use eleven distinct addresses. All ten targeted author validation cases passed locally.

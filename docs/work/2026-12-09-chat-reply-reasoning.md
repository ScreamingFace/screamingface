---
ticket: OME-2160
stack: screamingface-engine, screamingface (SDK), public-docs
status: done
started: 2026-12-09
finished: 2026-12-09
---

# chat-reply-reasoning — return the model's reasoning text in chat replies

## Intent

A chat reply returns the reasoning text its Final Step wrote, as `message.reasoning` (the field
name OpenRouter uses), and the SDK exposes it as `ChatMessage.reasoning`. Today the Engine reads
the reasoning only to ask whether there is any, then drops it, so the caller pays for text they
cannot read. Design: the OME-2160 ticket.

## Planned changes

- Engine: `world/model_response.py` keeps the text on `Choice`; new `world/chat_reasoning.py`
  (the per-chat-turn collector, 1 MiB cap that cuts out the middle); `world/connector.py` records the terminal round;
  `world/chat_final.py` carries it on `FinalCall`; `operation_calls.py` exposes the bound call
  fingerprint; `benchmarks/operation_outputs.py` gives the final operation's fingerprint;
  `world/chat_turn.py` picks the Final Step's entry; `chat/result.py`, `chat/wire.py`,
  `rest/chat_answer.py`, `chat/sse.py` carry it to the reply and the stream.
- SDK: `chat_completion.py` (`ChatMessage.reasoning`, `ChatDelta.reasoning`),
  `_inference/frames.py` (read the delta), CHANGELOG.
- Docs: `public-docs` chat API page and OpenAI guide.

## Test plan

- Engine `tests/unit/test_chat_reasoning.py`: both reply spellings; one model; Fusion returns the
  synthesizer's; Vote gives null; a shared call gives null; over 1 MiB both ends kept around a
  marker (size-only log); tools
  path; Benchmark run holds none; result rules; plain reply and stream shape.
- SDK `tests/test_chat_reasoning.py`: message and delta carry it; no key when absent; a second
  reasoning delta is refused; the reasoning is not sent back on the next turn.

## Acceptance

- A one-model chat reply whose provider sent reasoning returns it in `message.reasoning`.
- A reply with no reasoning keeps its CHAT_RESULT bytes and its SDK `to_dict` keys.
- No Benchmark record carries reasoning.

## Outcome

- **Actual files:** as planned, plus two edits to pre-existing tests: the stream/plain parity
  reference builder of `test_chat_stream_retry_flag.py` learns the reasoning field (and gains a
  reasoning row), and `test_reply_logprobs.py`'s pinned `Choice` field list gains `reasoning`.
- **Commits:** the commit of this PR.
- **Gates:** Engine 1,373 passed across 83 touched/importing test files; SDK 670 passed across
  40 chat and model-inference test files plus the docs page and snippet tests; ruff and pyright
  clean on touched files. New tests red on main: SDK 4 of 5 fail (the "not sent back" guard
  passes on main by design); Engine file fails collection (the collector module is new).
- **Review round 1 (owner decisions on the PR #2341 review page):** A1 regenerated the SDK
  public surface snapshot (owner-approved, `.claude/test-change-approvals/OME-2160.json`). A2 the
  final step now drops the `reasoning` key of a client's assistant message before the provider
  call, so echoed reasoning is never billed again (other keys such as `reasoning_details` still
  pass). N1 the collector is bound for the Final Step's identity only and holds one text per
  turn. N2 tests pin last-answer-wins and the optional rule (now documented as stricter than
  attribution). N3 a Gate or Router answer without tools is null (with tools the chosen branch's
  final call carries it); docs list the case. Targeted mutations: 11 of 12 caught; the survivor
  is the reducer early exit, which changes nothing because a reducer never has an entry.
  Gates after the round: Engine 1,382 passed in 83 files; SDK 678 passed in 41 files (surface
  test included).
- **Review round 2 (owner, 9 Dec):** a reasoning over 1 MiB no longer becomes null: it keeps its
  first and last 512 KiB with a marker between them, `[… N bytes of reasoning cut here: T bytes
  in total, 1 MiB kept …]`, because the conclusion is at the end and a partial text beats none.
  Cuts land on whole UTF-8 characters. Two tests pin it (both ends plus marker; a cut inside a
  2-byte character), and both fail on the drop-to-null code.
- **Review round 3 (PR reviewer, 9 Dec; owner decisions 11 Dec):** (1) the chat turn now fits
  its result to the 8 MiB limit the App reads it back with: when answer plus reasoning are over
  it, the reasoning keeps both ends sized to the room left (binary search on the JSON size,
  because escapes make JSON longer than text), or is dropped when not even the marker fits; the
  answer is never cut. A lone UTF-16 surrogate in reasoning becomes "?" instead of failing the
  turn. Five tests pin it (7.5 MiB answer plus 1 MiB reasoning, escaped text, no room, a whole
  turn over a lowered limit, a lone surrogate); all five fail on the code before the fix.
  (2) Pushed back: a spilled chat result is readable by any valid token, not only its caller,
  but the answer text already takes that path; binding stored chat results to the caller is its
  own change. (3) The two edited Engine tests are added to the owner-approved manifest.
- **Review round 4 (PR reviewer, 15 Dec):** (1) a source on the Final Step's route that is not a
  numbered binding (`other:/prov/a(...)` beside `model_1:/prov/a(...)`) lent its reasoning to
  `model_1`'s answer. The collector now counts every finished call with the Final Step's
  identity and keeps nothing when there are two, replacing last-answer-wins. (2) The retention
  wording is corrected: the collector lives for the turn, but a reply over 512 KiB stays in the
  result store for the 48-hour artifact TTL; the public guide says so, and the storage policy
  stays its own change. (3) The reply parser takes the first reasoning field that holds text, so
  a blank or non-text `reasoning_content` no longer hides `reasoning` or turns a
  reasoning-only reply into `aigateway_bad_response`. (4) The reasoning is cut once, when the
  turn fits its result, so the marker counts the original text and the bytes really kept, and
  a room too small for any text drops the reasoning. Each fix has a test that fails on the code
  before it.
- **Deviations:** the tools path keeps its reasoning on `FinalCall` rather than the collector
  (that collector already exists per turn). The SDK `to_dict` writes `reasoning` only when set,
  so existing dicts keep their keys. Cache hits checked live (below).
- **Live check (owner, 9 Dec, local stack on this branch, Kimi K2.6 on OpenRouter):** a plain
  reply returned 3,339 bytes of reasoning ($0.0116); the same call again was a gateway cache hit
  ($0) with the same reasoning; the streamed reply carried all of it in the first of 2 chunks; a
  Fusion of DeepSeek V4.1 Flash and GLM-5.3 with a Kimi K2.6 synthesizer returned the
  synthesizer's 10,364 bytes. The SDK's follow-up request was 1,469 bytes, so it did not resend
  the reasoning. Not run live: the Engine dropping a client-echoed `reasoning` key (Kimi took
  over 136 s on the follow-up and the call was stopped); a unit test pins it.

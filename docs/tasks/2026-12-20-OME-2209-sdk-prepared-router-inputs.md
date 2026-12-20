---
id: OME-2209
linear_url: https://linear.app/openmined/issue/OME-2209/add-sdk-prepared-router-input-authoring-transport-and-validation
status: In Progress
type: task
priority: high
labels: [client-sf, autonomous, agentic]
parent: OME-1306
created: 2026-12-20
closed:
---

# Add SDK prepared Router input authoring, transport, and validation

Implement prepared Router input authoring, transport, and validation in `packages/screamingface`:

- Export `PreparedRouterDefinition` and `PreparedRouterQuestion` with receipt metadata
  (`sha256`, `size_bytes`, whole-second UTC `expires_at`, and definition `revision`), keeping
  direct construction disabled via `TypeError`.
- Add `Client` / `AsyncClient` `prepare_router_definition(router)` and
  `prepare_router_question(text)`, inert `Router.with_prepared_definition(ref)`, and widened
  `Client.route_answer(profile, input: str | PreparedRouterQuestion)` while preserving the
  `str -> RoutedAnswer` overload.
- Implement `PUT /v1/router-inputs/{kind}/sha256/{hex}` transport, whole-second UTC receipt
  checks, size and character bounds (`65,536` UTF-8 bytes definition/carrier, `16,384` UTF-8 bytes / `C17` code
  points question, lone-surrogate refusal), and bounded retries across Cloudflare Access
  re-authentication.
- Enforce conditional fresh catalog validation (`If-None-Match` and `ETag` parity on `304`) for
  bound `Vote`-synthesized Routers, require `router-v1` + `router-input-ref-v1`, and handle `C13`
  `503 start_unconfirmed` / `409 run_canceled` responses on prepared calls.
- Update `tests/public_surface_snapshot.json` additively (`f440f1b5 -> 09f33f9a`) with the
  owner-approved test-change manifest for `OME-2209`, leaving wire execution gated until the
  Engine advertises `router-input-ref-v1`.

Spec: `docs/spec/2026-11-16-router-recipe-extension/` (`C1`-`C19`).
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-20-sdk-prepared-router-inputs.md`.
Branch: `OME-2209-sdk-prepared-router-inputs`.

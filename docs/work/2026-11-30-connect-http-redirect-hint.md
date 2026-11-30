---
ticket: OME-2090   # the source idea ticket; used for the PR on owner order (2026-11-30)
stack: screamingface
status: done   # planned | in_progress | done | blocked
started: 2026-11-30
finished: 2026-11-30
---

# connect-http-redirect-hint — a hint when the SF Engine redirects plain HTTP to HTTPS

## Intent

Source: OME-2090 (idea ticket). A user who sets `engine_url` to `http://` for a hosted SF
Engine sees only "SF Engine provider connection failed with HTTP 301" in the Connections
panel. The SDK must continue not to follow the redirect, but the error must tell the user to
set the `https://` address. Spec: `docs/spec/2026-11-30-connect-http-redirect-hint.md`. Plan:
`docs/plan/2026-11-30-connect-http-redirect-hint.md`.

## Planned changes

- `packages/screamingface/src/screamingface/_engine/connections.py` — `_response` gets
  `engine_url`; new `_https_redirect_hint`; `_raise_engine_failure` gets `hint`.
- `packages/screamingface/tests/test_connections.py` — new tests, appended.
- `packages/screamingface/tests/test_connection_panel.py` — one new test, appended.
- `packages/screamingface/CHANGELOG.md` — Unreleased entry.
- `docs/spec/2026-11-30-connect-http-redirect-hint.md`, `docs/plan/2026-11-30-connect-http-redirect-hint.md`, this ledger.

## Test plan

- Happy path: 301, 302, 303, 307 and 308 from an `http://` engine to `https://` on the same
  host give the hint with the HTTPS origin; message, code and status do not change.
- Boundaries: a port in the `Location` is kept; 443 is hidden; an IPv6 host has brackets;
  hostname compare ignores case; path and query of the `Location` are not shown.
- No hint: different host, look-alike host, no HTTPS upgrade, relative and scheme-relative
  `Location`, user info, bad port, unparseable `Location`, no `Location`, a non-redirect
  status with a `Location`, an engine that is already on HTTPS.
- Invariant: one request only. The SDK does not follow the redirect.
- Async client parity. Panel: the notice names the HTTPS address.

## Acceptance

- New tests are red before the change and green after it. Prior tests are unedited and green.
- `run_gates.py screamingface` is green.
- On the local kind cluster: the loopback panel works as before; the `http://` test domain
  shows the hint; the `https://` test domain reaches the login state.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned. `_engine/connections.py` (+43 −5 lines, 434 total): `_response`
  gets `engine_url`, new `_https_redirect_hint`, `_raise_engine_failure` gets the keyword
  `hint`. `tests/test_connections.py` (+167 lines, 6 new tests, 30 cases).
  `tests/test_connection_panel.py` (+20 lines, 1 new test). `CHANGELOG.md` (Fixes entry). The
  spec, the plan and this ledger. No prior test was edited.
- **Commits:** one focused commit on the branch `OME-2090-connect-http-redirect-hint`
  (renamed from `connect-http-redirect-hint` at PR-open):
  `fix(screamingface): name the HTTPS address when the SF Engine redirects plain HTTP`.
  Merged to `main` as the squash commit `c041914c9` (#2168) on 2026-11-30.
- **Gates:** RED first: 13 new cases failed because `hint` was `None` (the panel test
  included). GREEN: the two test files pass (106 cases). `run_gates.py screamingface`: ALL
  GATES GREEN on the second attempt. The first attempt was red on ruff (4 return statements
  in the new function, limit 3); the function now has 3. `run_gates.py repo`: ALL GATES GREEN.
- **Check on the local kind cluster** (`sf-prod`, SDK from this worktree, done two times, the
  second time on the final code):
  - Loopback edge `http://127.0.0.1:19108`: the panel lists 7 providers, no notice.
  - `http://aigateway-test.cuscuzymate.cc`: Cloudflare answers 301. The panel notice is the
    message plus "Hint: The SF Engine redirected to https://aigateway-test.cuscuzymate.cc.
    Set `engine_url` to that address." This request does not reach the cluster.
  - `https://aigateway-test.cuscuzymate.cc` with the tunnel started: the panel shows "login
    required" and the "Log in" button. No login was done. The tunnel was stopped after.
  - A local stand-in for a hosted edge in front of the kind edge (plain HTTP answers 301 to
    an HTTPS port; HTTPS is a proxy to `127.0.0.1:19108`): the `http://` address shows the
    hint with the HTTPS address and its port. With that address in `engine_url`, the panel
    lists the 7 providers from the cluster. The stand-in logged one `HEAD /` and one
    `GET /v1/connections` on plain HTTP per panel, all answered 301 and none followed.
- **Deviations:**
  - One planned no-hint case was removed from the new test: a `Location` with a port that is
    not a number. httpx refuses that header before the SDK gets a response, and the result is
    `EngineUnavailableError`, as before this unit. A port that is out of range
    (`:99999`) and an unparseable `Location` cover the parse-error branch.
  - The panel test uses a loopback engine URL. The access-probe path of a non-loopback
    address was checked on the kind cluster, not in a unit test.
  - No new issue was filed. On owner order the PR uses the source ticket `OME-2090`, and the
    CHANGELOG entry names it.

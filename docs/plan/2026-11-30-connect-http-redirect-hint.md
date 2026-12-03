# Plan — a hint when the SF Engine redirects plain HTTP to HTTPS

Spec: `docs/spec/2026-11-30-connect-http-redirect-hint.md`. One SDLC unit, SDK only (`packages/screamingface`),
`sdlc-python` loop.

1. **RED.** Append tests to `tests/test_connections.py`: the hint for each redirect status;
   the port rules (kept, 443 hidden, IPv6 brackets); one request only (no follow); each
   no-hint case (different host, no upgrade, relative, user info, bad port, no `Location`,
   non-redirect status, engine already on HTTPS); the async client. Append one test to
   `tests/test_connection_panel.py`: the panel notice names the HTTPS address.
2. **GREEN.** In `src/screamingface/_engine/connections.py`: `_response` gets
   `engine_url`; a new `_https_redirect_hint(response, engine_url)` makes the hint;
   `_raise_engine_failure` gets a keyword `hint` and passes it to `ProviderConnectionError`.
   No other module changes. Prior tests stay unedited.
3. **Gates.** `uv run .claude/scripts/run_gates.py screamingface` one time.
4. **Check on the local kind cluster** (`sf-prod`), with the SDK from this worktree:
   - Loopback edge `http://127.0.0.1:19108`: the panel lists providers as before.
   - `http://aigateway-test.cuscuzymate.cc` (Cloudflare redirects to HTTPS): the panel
     shows the hint with the HTTPS address.
   - `https://aigateway-test.cuscuzymate.cc` (tunnel to the cluster, Cloudflare Access):
     the panel reaches the usual login state. No login is done.
5. **Close.** CHANGELOG Unreleased entry, ledger outcome, commit. PR and ticket on owner order.

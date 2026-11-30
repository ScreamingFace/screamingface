# A hint when the SF Engine redirects plain HTTP to HTTPS

Source: OME-2090 (idea ticket, GitHub issue #2166). SDK only (`packages/screamingface`).

## Problem

A user set `engine_url` to `http://fusion.staging.screamingface.ai` and ran `sf.connect()`.
The Connections panel showed only "SF Engine provider connection failed with HTTP 301".
The hosted hostnames redirect plain HTTP to HTTPS. The SDK is correct not to follow the
redirect, but the message does not tell the user that the fix is `https://`.

## Behavior

When a provider-connection request (`/v1/connections` and the paths below it) gets a
redirect answer, the `ProviderConnectionError` carries a hint if all of these are true:

- The status is a redirect status (301, 302, 303, 307 or 308) with a `Location` header.
- The configured `engine_url` has the scheme `http`.
- The `Location` has the scheme `https` and the same hostname as `engine_url`.
- The `Location` has no user name or password, and its port (if it has one) is a number.

The hint is:

> The SF Engine redirected to https://HOST[:PORT]. Set `engine_url` to that address.

- HOST is the hostname from the configured `engine_url`. PORT is the port from the
  `Location`. Port 443 is not shown. An IPv6 host is shown in brackets.
- The path, the query and the fragment of the `Location` are never shown.
- The message, the code (`connection_engine_error`), the status and `permanent` do not
  change. Only `hint` is new, so `user_message` and the panel notice gain one sentence.
- In all other cases there is no hint, as before. Examples: a redirect to a different host
  (a Cloudflare Access login), a redirect that stays on `http`, a relative `Location`.

## Invariants

- The SDK never follows the redirect. It sends one request and reports the answer.
- The hint names only HTTPS on the host that the caller configured. A `Location` header
  comes from the server, and on plain HTTP a third party can change it. It must not be able
  to send the caller to a different host.
- Local engines on `localhost`, `127.0.0.1` and `::1` continue to work on plain HTTP.

## Scope

- All callers of the provider-connection adapter get the hint: `sf.connect()`,
  `Client.connect()`, `sf.ConnectionPanel`, `client.connections.*`, sync and async.
- Not in scope: an HTTPS check on the panel path (idea 1 of the ticket). Module-level
  `sf.connect()` builds the panel in `_default_client.py` and does not call
  `Client.connect()`, and the panel and the HTTPS check use two different definitions of a
  local address. That change needs its own decision.
- Not in scope: other Engine requests (runs, benchmarks, credits) on an `http://` address.

# AI Gateway Deployment

This runbook deploys `apps/aigateway` as a containerized FastAPI service on Kubernetes. The app chart is database-agnostic: it reads `AIGATEWAY_DATABASE_URL` from a Secret and runs Tortoise migrations as a Helm pre-install/pre-upgrade Job.

## Artifacts

- Container image: `ghcr.io/screamingface/screamingface-aigateway:<version>`.
- App chart: `oci://ghcr.io/screamingface/screamingface/charts/aigateway`.
- Demo database chart in this repo: `apps/aigateway/charts/db`.

The demo database chart is a single `postgres:16-alpine` Deployment with a PVC. It is useful for k3s smoke tests and demos, but it has no HA, backups, PITR, or managed upgrade policy.

## Local k3s Smoke Image

Build an amd64 image for a single-node Linux k3s server:

```bash
docker buildx build \
  --platform linux/amd64 \
  -f apps/aigateway/Dockerfile \
  -t ghcr.io/screamingface/screamingface-aigateway:sf186-local \
  --load \
  .
```

Import the local image into k3s containerd when you do not want to push a temporary tag:

```bash
export K3S_SSH_TARGET='adminuser@k3s-host.example.com'

docker save ghcr.io/screamingface/screamingface-aigateway:sf186-local \
  | ssh "$K3S_SSH_TARGET" \
      "sudo k3s ctr -n k8s.io images import --platform linux/amd64 -"
```

Verify it is available to pods:

```bash
ssh "$K3S_SSH_TARGET" \
  "sudo k3s ctr -n k8s.io images ls | grep screamingface-aigateway"
```

## Demo Database

Install the generic Postgres chart with the AI Gateway values overlay:

```bash
helm upgrade --install aigw-db apps/aigateway/charts/db \
  --namespace aigw \
  --create-namespace \
  --values apps/aigateway/charts/db-aigateway.values.yaml \
  --wait
```

The chart creates `Secret/aigw-db` with `username`, `password`, `database`, and `database-url`. The app chart consumes only the `database-url` key.

For production, replace this chart with managed Postgres or a Postgres operator. Create a Secret with a `database-url` key and point `database.existingSecret` at it.

## App Install

Use a real HTTPS hostname in production. For a temporary k3s smoke test, set
`AIGW_SMOKE_HOST` locally to a disposable DNS name that resolves to the server. A service such as
`nip.io` can provide that mapping without committing a machine address to this runbook.

```bash
export AIGW_SMOKE_HOST='aigateway.example.com'

helm upgrade --install aigw apps/aigateway/charts/aigateway \
  --namespace aigw \
  --set image.tag=sf186-local \
  --set ingress.className=traefik \
  --set "ingress.hosts[0].host=${AIGW_SMOKE_HOST}" \
  --set "ingress.hosts[0].paths[0].path=/" \
  --set "ingress.hosts[0].paths[0].pathType=Prefix" \
  --set "publicUrl=http://${AIGW_SMOKE_HOST}" \
  --wait
```

Quote indexed `--set` keys in shells such as zsh. If you override a list item, set the full `host` and `paths` structure.

## Production Secrets

By default the app chart creates `Secret/aigw-auth` and preserves generated values across Helm upgrades when it can read the existing Secret. For production, prefer creating the auth Secret yourself and installing with `auth.createSecret=false`.

```bash
kubectl -n aigw create secret generic aigw-auth \
  --from-literal=jwt-secret="$(openssl rand -base64 48)" \
  --from-literal=admin-password="$(openssl rand -base64 24)"

helm upgrade --install aigw oci://ghcr.io/screamingface/screamingface/charts/aigateway \
  --version 0.2.0 \
  --namespace aigw \
  --set auth.createSecret=false \
  --set auth.existingSecret=aigw-auth \
  --set database.existingSecret=aigw-db \
  --set database.existingSecretKey=database-url \
  --set publicUrl=https://aigateway.example.com
```

## Smoke Checks

Run the Helm test and check public health:

```bash
export AIGW_SMOKE_HOST='aigateway.example.com'

helm test aigw --namespace aigw --timeout 3m
curl -fsS "http://${AIGW_SMOKE_HOST}/healthz"
```

Check gateway login without printing the token:

```bash
ADMIN_PASSWORD=$(kubectl -n aigw get secret aigw-auth \
  -o jsonpath='{.data.admin-password}' | base64 --decode)

STATUS=$(curl -fsS -o /tmp/aigw-login.json -w '%{http_code}' \
  -H 'content-type: application/json' \
  --data "{\"username\":\"admin\",\"password\":\"$ADMIN_PASSWORD\"}" \
  "http://${AIGW_SMOKE_HOST}/v1/auth/login")

python3 -c 'import json; print(bool(json.load(open("/tmp/aigw-login.json")).get("token")))'
```

## SF External Mode

Point SF at the deployed gateway instead of the local managed runner:

```bash
SF_AIGW_BASE__MODE=external \
SF_AIGW_BASE__GATEWAY_URL=https://aigateway.example.com \
uv run sf run --no-ssl
```

External HTTP URLs are blocked by default unless they are loopback. For a temporary HTTP-only k3s smoke test, set `SF_AIGW_ALLOW_INSECURE_EXTERNAL=1` only for that process.

The SF status endpoint should move from `login_gateway` to `healthy` after logging into the gateway through `/aigateway/session/login`.

## Migrations

The app chart runs:

```bash
python -m tortoise -c aigateway.db.TORTOISE_CONFIG migrate
```

This runs in a Helm hook Job before app Deployment rollout. Do not run `Tortoise.generate_schemas()` in production and do not run migrations in app startup.

### Rolling back the request-cache schema resets the cache

`0010_simplify_request_cache` removes the unused account/profile-scoped preflight schema. Its upgrade
clears the cache before dropping those columns and renaming the plaintext response field to
`response_json`. Cache rows are disposable, so no mixed encrypted/preflight payload is retained.

Before rolling back past `0010`, disable the cache and quiesce every app replica so no writer can
refill the table during the downgrade. Clear the cache, then downgrade. Migration `0010` also clears
rows automatically at the beginning of its reverse path as a final safety net. The empty table can
then regain the removed non-null columns, and the following `0009` downgrade can restore
`expires_at NOT NULL`:

```sql
DELETE FROM request_cache_entries;
```

That is a deliberate cache reset, not application-data loss. The table contains only the global
request cache; it stores no account/profile identity.

### Stage E retired the Profile storage: rollback floor and upgrade path

Stage B (`OME-1208`) moved provider-credential authority from Profiles to Connections. Stage E
(`OME-1138`) retired the Profile routes, readers and writers, deleted the Profile code, and shipped
a one-off purge of the stored Profile rows. The paragraphs below say what follows for an operator.

**Rollback floor after the purge.** E5b (`1ccf80a89`, #1573) added the offline command
`python -m aigateway.purge_profile_history`. In every account it can prove, its `--apply` deletes
the Profile index rows and every provider-credential blob that no Connection addresses; it skips the
rest entirely. Once `--apply` has run against an environment's database, every image that runs
there must include E4b (`f7e54869b`, "stop writing Profile documents", #1516). An image older than
E4a reads Profile documents the purge deleted, and an image older than E4b writes them again. Every
0.2.x release predates E4b. The database backup taken before `--apply` is the only way back to the
purged data.

**Keep the release's values in every upgrade below.** Each `helm upgrade` in this section passes the
same values files and `--set` arguments as the current release, and changes only what its step
names: the chart and `image.tag` in an upgrade, `replicaCount` when stopping. Helm reuses a
release's values only when an upgrade passes no value flag at all, so an upgrade given just
`--set image.tag=…` or `--set replicaCount=0` starts from the chart defaults: settings such as
`database.existingSecret`, `auth.existingSecret`, `publicUrl` and the ingress fall back to their
defaults, and the pre-upgrade migration Job runs with that configuration first. Without the original files, save the
release's values and pass them back with `-f`:

```bash
helm -n aigw get values aigw -o yaml > aigw-values.yaml
```

The file holds every value given with `--set`, secrets included; keep it out of version control.
`--reuse-values` is not a substitute: it also replaces the new chart's defaults with the old
release's, so a value that a newer chart adds gets no default.

**Upgrade path for a Helm install that still holds Profile rows.** Since E4a (`b66f94f08`, #1491) a
Profile-only credential no longer resolves, and E5c (`7cb093014`, #1596) deleted both offline
commands, `migrate_profiles` (the Stage B backfill) and `purge_profile_history`. No image built from
`7cb093014` onward, including any release cut after it, can migrate or purge Profile rows.
Such an install therefore upgrades in two steps:

1. Upgrade the gateway itself, every replica, to an E5b-era image: one built from `1ccf80a89` or a
   later commit before `7cb093014`. Use this repository's chart, `apps/aigateway/charts/aigateway`.
   Its only change from `1ccf80a89` to `e915d8037` is the opt-in `remoteEndpoints` block
   (`143d4bcf8`, #1606), which renders nothing while unset; leave it unset for this step. Upgrade
   with the release's values and `--set image.tag=main-1ccf80a` (the dev build of `1ccf80a89`; dev
   builds are tagged `main-<first 7 characters of the commit SHA>` and are built for amd64 only).
   Its pre-upgrade Job applies the migrations. The purge's `--apply` needs E5a (`8cb1e54e0`) or
   later on every replica, which an E5b-era image includes: an older replica's PUT on a deleted
   account could adopt a leftover blob, and a deleted account has no row for the purge to lock.
   Then run both commands in one of the upgraded gateway pods, dry run first, with a database
   backup before each `--apply`:

   ```bash
   python -m aigateway.migrate_profiles --dry-run --all
   python -m aigateway.migrate_profiles --apply --all --journal /tmp/backfill.jsonl
   python -m aigateway.purge_profile_history --dry-run --all
   python -m aigateway.purge_profile_history --apply --all --journal /tmp/purge.jsonl
   ```

   After each `--apply`, copy its journal out of the pod (`kubectl cp`, for example) before the pod
   restarts, because `/tmp` does not survive a restart.

   The backfill migrates each pair it can prove onto a Connection and reports every other pair as
   `quarantined` or `none`, with a category. A pair left `none` is served from its single active
   Connection, like any pair the backfill never touched; a user without one connects the provider
   again through the Connection API. A `quarantined` pair must be settled before the gateway runs
   an image that includes L4a; see "Before an image that includes L4a" below.

   The backfill goes first because the purge skips, whole, any account that still has a Profile
   document naming a blob no Connection addresses on a pair that is not migrated; it also skips an
   account with a `quarantined` pair. The backfill exits 3 when an account lost a race with a
   concurrent write and was rolled back; run it again. The purge exits 4 when it kept something the
   operator must review: a skipped account (its `skipped` field names the reason), a `legacy_index`
   of `kept_*`, or `kept_unproven_rows` above 0. Both commands exit 2 when they refuse to run
   without the master key.
2. Upgrade to an image built from `7cb093014` or later. Profile rows the purge did not delete are
   inert there. If that image includes L4a (`e915d8037`), run the precondition below first.

This procedure covers Helm installs only; local SQLite installs are not covered. It does not apply
to 0.2.0 either, which kept Profiles in the operating system's credential store, not in the
database.

**Before an image that includes L4a (`e915d8037`, #1614).** From L4a on, a pair marker has two
states, `none` and `migrated`, and a stored `quarantined` row is a data error: chat answers 500 for
that account, the `GET /v1/provider-access` listing fails for it, and the admin inventory refuses
it. Settle the leftover rows with no gateway running, in this order:

1. Take a database backup.
2. Stop every gateway replica. Rerun the release's `helm upgrade` with its current chart, image
   and values, adding only `--set replicaCount=0` (see "Keep the release's values" above), then wait
   until no gateway Pod is left (release and namespace `aigw`, as above):

   ```bash
   kubectl -n aigw wait --for=delete pod \
     -l app.kubernetes.io/instance=aigw,app.kubernetes.io/component=gateway --timeout=5m
   ```

   A gateway older than L4a writes a pair's marker back as it read it, fenced only by the row's
   `generation`, which the statements below do not change. An OAuth flow started before them and
   finished after them (its start waits in the Pod's memory for up to 10 minutes) would therefore
   write `quarantined` back. Stopping the Pods ends those flows.
3. Run the count, the change and the recount in one transaction, with `psql -v ON_ERROR_STOP=1`:

   ```sql
   BEGIN;
   SET LOCAL lock_timeout = '5s';
   SET LOCAL statement_timeout = '15s';
   SELECT count(*) FILTER (WHERE migration_state = 'quarantined') AS quarantined,
          count(*) FILTER (WHERE migration_note IS NOT NULL) AS noted
     FROM provider_credential_slots;
   UPDATE provider_credential_slots SET migration_state = 'none', migration_note = NULL
     WHERE migration_state = 'quarantined';
   UPDATE provider_credential_slots SET migration_note = NULL
     WHERE migration_note IS NOT NULL;
   DO $$
   BEGIN
     IF EXISTS (SELECT 1 FROM provider_credential_slots
                WHERE migration_state = 'quarantined' OR migration_note IS NOT NULL) THEN
       RAISE EXCEPTION 'quarantined or migration_note rows remain';
     END IF;
   END $$;
   COMMIT;
   ```

   Record the first count. If any statement fails, nothing is committed; fix the cause and run the
   transaction again.
4. Upgrade the release to the L4a image with the same values, changing `image.tag` and setting
   `--set replicaCount=<your replica count>`. Its Pods are the first to take traffic again.

A pair set to `none` is owned by its Connections: one active Connection serves it, two or more are
refused as ambiguous (`409 connection_ambiguous`; the availability listing shows `error`), and with
none the user connects the provider again. Profile rows the purge kept for such an account stay
inert. Source: `docs/spec/2026-10-29-ome-1138-closeout.md` §4.2 and §4.10 item 5.

**The `migration_note` column goes in two releases (L4c).** An image declares every field of its
marker model in its queries, so the column outlives the field by one gateway release:

- L4c-1 (migration `0016_forget_migration_note`, `396298f6c`, #1774; gateway 1.0.1) stops
  declaring the field and runs no SQL; the column stays, unread and unwritten.
- L4c-2 (migration `0017_drop_migration_note`) drops the column. From an image that includes
  L4c-1 the upgrade has no window. From an image before L4c-1, one pre-upgrade Job runs `0016` and
  `0017` while the old Pods still serve. Until the new Pod is ready, a Connection write on an old
  Pod (creating, re-keying or deleting a Connection, an OAuth connect) can answer a server error:
  the queries that lock or insert the marker row name every declared field. Model calls and
  listings keep working, because marker reads name their columns. The owner accepts this window
  (2026-11-16).
- `0017` also refuses, with nothing changed, while any marker row is `quarantined` or carries a
  note; the precondition above leaves none.

**Rolling back below L4c-1 needs the `0017` downgrade first.** The chart's migration Job runs only
before an install or an upgrade, never on `helm rollback`. Before rolling back from an image that
includes L4c-2 to one older than L4c-1, run the downgrade in a gateway Pod of the current image:

```bash
python -m tortoise -c aigateway.db.TORTOISE_CONFIG downgrade models 0016_forget_migration_note
```

It re-adds the column, nullable and empty, which the running image does not read. A rollback to an
image that includes L4c-1 needs no downgrade. Source: `docs/spec/2026-10-29-ome-1138-closeout.md`
§4.3 and §4.10 item 4.

**The retired Profile routes answer 410.** Since E3 (`08f534317`, #1464) the 13 Profile routes
under `/v1/auth/profiles`, `/v1/auth/{provider}/profiles` and
`/v1/admin/accounts/{account_id}/profiles` answer `410 Gone` with `Cache-Control: private, no-store`
and this body:

```json
{"detail": {"code": "legacy_profile_api_retired", "message": "…", "successor": "<METHOD> <path>"}}
```

The answer is static. It needs no token, does not read the request body, touches no storage and
writes no audit record, and the routes are gone from the OpenAPI schema. A 410 with this code means
a client still calls the Profile API and must move to the route named in `successor`. The admin
`PATCH /v1/admin/accounts/{account_id}/profiles/{provider}/{name}` has no successor (`null`): a
provider pair has no name or label to edit. The retirement has "no `Deprecation`/`Sunset` window",
and the 410 answers are permanent. The full route table is `RETIRED_ROUTES` in
`apps/aigateway/src/aigateway/routes/legacy_profiles_retired.py`.

Sources:

- Rollback floor and upgrade path: `docs/spec/2026-10-21-OME-1715-e5-history-cleanup.md` lines
  141–143 (C6), 153 and 156–160 (the purge precondition) and 216–217 (Q5); the header of the
  deleted `purge_profile_history.py`
  (`git show 1ccf80a89:apps/aigateway/src/aigateway/purge_profile_history.py`).
- The 410 answer: `docs/spec/2026-10-14-OME-1209-retire-legacy-profiles.md` §3 R1 and §7 Q1;
  `apps/aigateway/src/aigateway/routes/legacy_profiles_retired.py` for the `{"detail": {...}}`
  envelope; `docs/spec/2026-10-29-ome-1138-closeout.md` §7 (the 410 shells are permanent).

## The Global Response Cache

`config.requestCache.enabled` (env `AIGW_REQUEST_CACHE_ENABLED`) turns on **one global cache shared
by every caller of the gateway**. The Helm chart enables it by default; set the value to `false` to
opt out. The standalone app default remains off. Enabling it is a decision about data sharing, not
a performance setting.

**It is not gateway-wide.** Of the eight registered providers, **anthropic**, **openai**,
**openrouter** and eligible **huggingface** requests can be served from cache in this release —
huggingface only *partly* (see below). Requests to **antigravity**, **codex**, **gemini-cli** and
**ollama** bypass it entirely and always dispatch. Caching a provider requires that provider to
declare what *it* contributes to the upstream call (`global_cache_projection`), and those four
inherit the bypassing default, so there is nothing safe to key on. Expect a 100% miss rate on
those four and do not read it as a fault.

**The four cacheable providers are not gated the same way, and the difference matters because this
table describes the pre-credential cache stage itself — not checks that run only after a miss:**

| Provider | Provider switch checked before cache | Additional cache-participation gate |
| --- | --- | --- |
| `anthropic` | none | none beyond projection and shared request eligibility |
| `openai` | none | requested-model and ambient-state runtime certification |
| `openrouter` | its own enabled flag | none beyond projection and shared request eligibility |
| `huggingface` | none | pinned-backend rule below, router-base certification and ambient-state runtime certification |

OpenRouter does have additional dispatch-time protection against unsafe ambient LiteLLM state, but
that runs only on a miss. A cache hit returns before dispatch, so it is not a cache-participation
gate and is deliberately not represented as one here. Anthropic likewise has no separate
participation override; it inherits the default after its projection accepts the request.

Direct **openai** is the one to read twice: it has **no OpenRouter-style operator switch**, so
`requestCache.enabled` is the only lever that turns its caching off. That is not the same as
caching unconditionally — its runtime guard still declines per request when the model is
ambiently aliased or the process carries LiteLLM state that would reroute the call. Plan for
OpenAI responses to be cached and cross-account replayable whenever the cache is on.

#### Hugging Face: only a pinned provider participates

A Hugging Face model id may end in `:<suffix>`, and the suffix means one of two different things.
Only the first is cacheable:

| Request | Cached? | Why |
| --- | --- | --- |
| `huggingface/<org>/<model>:<provider>` — a **known partner slug** (`:novita`, `:groq`, …) | **yes** | one fixed backend answers, so the stored row describes the next identical call |
| `huggingface/<org>/<model>` — no suffix | no | the router picks a backend **per request** (equivalent to `:fastest`) |
| `:fastest`, `:cheapest`, `:preferred` — routing **policies** | no | a selection rule, not a backend. `:preferred` follows the **requesting account's** preference order, so it is identity-dependent and the global key is identity-free |
| an unrecognised suffix | no | fail closed — unknown means unproven |
| any request from a process with unsafe ambient LiteLLM state, or with `router_api_base` overridden away from the official router | no | the projection would describe a call this process is not making |

Bypassing requests **still dispatch normally** — this narrows caching, never validity. The
allowlist is a reviewed transcription of the Hugging Face partner table, so a newly launched
partner is simply uncached until it is added.

**Operator consequence — cross-account replay of gated repositories.** A cacheable Hugging Face
response is stored globally and replayed to any caller whose request keys identically, **before
any credential is resolved**. Many Hugging Face repositories are *gated*: access requires
per-account licence acceptance. A row filled by an account that accepted the licence can therefore
be served to an account that never did. The cache changes **who may read a stored answer**, never
what goes on the wire — but if your deployment serves multiple tenants and relies on Hugging Face
gating for licence compliance, that is a decision to take deliberately, not a side effect to
discover. Set `config.requestCache.enabled=false` to opt out.

### What it does

- **Cross-user replay of the *effective* request.** The key combines the caller's own request body
  with the cacheable provider's declared projection of the output-affecting normalization it will
  apply later; stored profile defaults are no longer merged into requests (OME-1323). Callers send
  model parameters with each request and system instructions as system-role messages. Two callers
  share a stored response when both the request and provider projection are identical, so callers
  who send different system messages or sampling parameters correctly do **not** share one. Profile
  name and account identity never enter the key, and neither do auth mode, provider credentials, API
  keys or OAuth tokens. On a hit no provider request is made and no provider credential is read.
  There is no per-user or per-account partition; that is the feature, not a leak.
- **Default-on per request, opt-out per request.** With the operator flag on, an eligible request
  participates in the cache by default. A caller who must not be served a stored answer sends
  `{"cache": {"use-cache": false}}` in the request body and gets a normal dispatch.
- **One deliberate repeat: the Attempt number.** A Benchmark that asks each Case several times
  (OME-1458) sends Attempt 2 and later with `{"cache": {"attempt": 2}}` (an integer of at least 2;
  Attempt 1 sends nothing). The reply is stored under the request plus that number, so Attempt 2
  is never served Attempt 1's answer and a rerun of Attempt 2 is served its own. A request without
  the number keys exactly as before. Any other control field still bypasses the cache.
- **First successful fill wins, permanently.** Rows are created, never overwritten. Whatever the
  first caller's request produced is what everyone receives from then on. A concurrent second fill
  is discarded, not merged.
- **No expiry.** Global rows are written with `expires_at = NULL` and are never collected by the
  TTL purge. "Indefinite" is literal.

### Who can *ask* is a wider set than who can read

The access-control question the cross-user replay raises is not "who may read
`request_cache_entries`" — it is **who may send a request that is answered from it**. Those are
different sets and the second is larger, because reproducing a cached request needs only the
request itself — never a provider credential.

**The boundary is the edge, not the gateway.** In `cloudflare_headers` mode the gateway *trusts*
`X-User-Email` as already-verified identity; it does not authenticate the caller itself. Cloudflare
Access, plus `allowedNetworks` and the NetworkPolicy that keep the gateway internal-only, are what
decide who may ask. Review those before enabling the cache — there is no gateway-side setting that
narrows who a hit may be served to.

**A caller needs no provider credential, and a hit reads no credential data at all.** A hit reads
no provider API key and no OAuth token and makes no provider request: the key is built from the
request body alone.

So a caller with no Connection for this provider is served from cache normally, and so is a caller
whose Connection is still pending authorization or already errored, because the lookup runs before
any credential is resolved.

What survives is the part that matters for access control: **a principal who has never configured a
usable provider credential is still served responses another account paid for.** Treat this as a
**new capability** rather than a widened one — before the global cache such a caller could obtain
nothing at all. It matters most in `cloudflare_headers` mode, where an unrecognised email
**auto-provisions** an account instead of being rejected.

### Response-cache reads do not use the master key

The cached response is plaintext compact JSON in `response_json`. Reading it does not resolve a
secret provider, validate an encryption canary or decrypt the response body.

A hit never reads the selected provider API key or OAuth token, and never dispatches to the
provider.

### A hit replays the first caller's credential *type*, not only their answer

The cache key is the effective output-affecting model call and deliberately carries **no credential
and no auth-mode term** (`core/request_cache/global_keys.py`); `api_key` sits in
`EXCLUDED_TRANSPORT_FIELDS`. But the upstream call is not the same across credential types: an
Anthropic **OAuth** subscription credential gets the Claude-Code attribution system block added and
the caller's system messages hoisted (`plugins/anthropic_provider/chat_handler.py`), while a raw
`sk-ant-` API key deliberately must not carry that block.

Both produce the same cache key, so **whichever credential type filled a row first fixes the shape of
the upstream call for everyone**. An API-key caller can be served text that its own credential type
would not have produced, and vice versa. The block's *content* is folded into the provider's
`provider_adapter_revision`, so changing it abandons rows filled under the old block — but *whether*
it applied is not in the key. A deployment that mixes OAuth and API-key credentials for one provider
and needs that distinction preserved must opt those requests out with `use-cache=false`.

### `enabled: true` is the complete response-cache switch

`AIGW_REQUEST_CACHE_ENABLED=true` makes the response cache available. There is no response-cache
master-key precondition or acknowledgement flag. `AIGATEWAY_SECRET_KEY` and `auth.secretKeyKey` still
control encryption of provider credentials, OAuth tokens and other credential blobs.

**`AIGW_AUTH_MODE=disabled` is not a refusal, and is worth understanding separately:** with auth off,
every peer who can reach the port is the same anonymous principal, so the cached corpus is common to
everyone with network access rather than shared between identified users.

### Growth is unbounded — monitor it

There is no TTL and no eviction policy for global rows. Size grows with the number of distinct
requests the gateway has ever answered, and each row holds a full plaintext provider response.

```sql
SELECT count(*) AS rows,
       pg_size_pretty(pg_total_relation_size('request_cache_entries')) AS size
FROM request_cache_entries;
```

Watch this table's size like any other unbounded table and prune deliberately (for example by
`created_at`, or by `hit_count = 0` for rows nothing has ever reused). Pruning is safe at any time:
a deleted row is a cache miss, and the next caller re-fills it.

**Rows carry the provider that filled them, so a reset does not have to be all-or-nothing.** To
drop only Hugging Face rows — after a partner-allowlist correction, say, or to retire replayable
gated-repository answers — without discarding every other provider's cache:

```sql
DELETE FROM request_cache_entries WHERE provider = 'huggingface';
```

That removes Hugging Face cache rows and nothing else; substitute any other provider name to
narrow the same way. It is a targeted version of the full reset, not a different mechanism, and
carries the same guarantee: the next caller re-fills what was removed. There is no runtime
endpoint for this — it is a deliberate database operation, on purpose.

### Plaintext storage boundary

Global response rows are readable to anyone with database, replica, snapshot or backup access. If a
class of response must not be stored or replayed across users, send `use-cache=false`.

### Accounting boundary and the cached metadata block

A cache hit is **in scope** for accounting as of migration `0011`. It still performs no provider
dispatch, so a hit still produces no provider-side usage record of its own. Do not read cache-hit
volume out of provider billing. Saved cost comes from the gateway's own stored metadata.

**A nullable `metadata_json` column.** Migration `0011` appends `metadata_json` last on
`request_cache_entries`. The column is nullable with no default. On Postgres the operation
rewrites nothing and touches only the catalog — but it still needs `ACCESS EXCLUSIVE` for the
instant it applies, and a *queued* request for that lock sits at the head of the lock queue, so
every later cache read queues behind it too. The migration runs the `ADD COLUMN` under a
3-second `SET LOCAL lock_timeout`. If it cannot get the lock inside that window the migration
**fails** and the operator reruns it — this is deliberate, on purpose, and there is no retry: a
waiting `ACCESS EXCLUSIVE` blocking every later reader is worse than a failed migration, so
leaving the queue is the safe direction. Retrying was considered and dropped — five short
attempts against a lock held by the snapshot exporter (`snapshot_export.py`, up to 600 s per
export) would nearly always exhaust anyway, and making the migration non-atomic to allow retries
would have cost the downgrade path its all-or-nothing property. The realistic conflicting holder
is a snapshot export in progress; avoid running a migration and an export at the same time. On
SQLite it is a plain in-place `ADD COLUMN`.

**A snapshot merge takes no table lock, and does not stall serving.** An earlier revision of this
feature had `merge` take `SHARE ROW EXCLUSIVE` on `request_cache_entries` for its whole
transaction, to make the degraded-row count below exact. That was withdrawn: serving a cache
**hit is a write** — it bumps `hit_count`/`last_hit_at` under an ordinary `UPDATE`, taking `ROW
EXCLUSIVE`, which conflicts with `SHARE ROW EXCLUSIVE` — and the store awaits that bump before
returning the cached body, so every hit on the table stalled for the merge's duration. That
contradicts this deployment's standing guarantee that a load never blocks serving, and a sharper
telemetry field does not buy it back. **A `merge` restore needs no maintenance window**; it runs
beside live traffic, and the cost is that `metadata_degraded` is a lower bound rather than an
exact count (below).

**The block is roughly 400 bytes.** It holds the canonical token usage, the direct cost, the
provider latency, the response model and a schema id. The gateway writes the block at write time
from the raw provider response, so the block proves raw-JSON provenance. The block never enters
`response_json`. The cache key and the response size cap are therefore unchanged. A block that
somehow exceeds 2,048 bytes is dropped whole, not trimmed.

**`NULL` means unknown, and it is never read as `0`.** Every legacy row keeps `metadata_json =
NULL`: rows written before migration `0011`, rows loaded from a seed package that carries no
metadata, and every Tavily retrieval row. A hit on such a row still serves the cached body, and
the cost is reported as unknown. The
gateway never infers a cost from `response_json`. A block that cannot be built, serialized or
parsed also degrades to `NULL`. No metadata failure ever fails a request or loses an answer.

**Restoring a pre-`0011` archive erases the metadata of every row it collides with.** This is the
one way a row goes from known back to unknown, and it is easy to trigger by accident: a snapshot
taken before migration `0011` has 12 columns and no `metadata_json`, so every staged row carries
`NULL` there — and both load modes write content columns wholesale, `merge` included. Merging such
an archive to patch a gap therefore sets `metadata_json = NULL` on each live row whose cache key it
matches, discarding blocks the gateway had already accumulated. The erasure is still permitted —
nothing fails — but it is no longer silent: the merge counts the rows it degrades and reports the
total as `metadata_degraded` on the load outcome, on the job record, in the admin API, and as a
warning. Those keys also stop reporting saved cost and start counting as
`cache.saved_cost.unpriced_hits` on later runs. Before merging an archive, check whether its header lists `metadata_json`; if it
does not, expect to lose the block on every overlapping key and re-accumulate it through live
traffic. A post-`0011` archive is unaffected — it carries the column and restores real blocks.

**`metadata_degraded` is a lower bound — read `0` as "none observed", never "none occurred".** It
covers both ways a merge degrades a row: the archive carries no block for the key, and the archive
carries the block the row already had beside a *different* `response_json`, which trips the
stale-metadata trigger below. What it cannot cover is timing. The count is taken one statement
before the merge and without a table lock, so a cache fill that commits in that window is degraded
without being counted. The error only ever runs downward: the number never blames a restore for a
degradation that did not happen. If you need to reconcile exactly, compare
`count(*) FILTER (WHERE metadata_json IS NULL)` before and after the load on a quiet deployment.

**A second, automatic path degrades a row the same way.** A Postgres-only `BEFORE UPDATE`
trigger, `request_cache_entries_metadata_follows_response`, clears `metadata_json` on any
`UPDATE` that changes `response_json` without setting `metadata_json` in the same statement. This
is what protects the deployment from a **pre-`0011` binary** running against the widened table —
a rolling upgrade or a rollback pod that has never heard of `metadata_json` still updates
`response_json`, and without the trigger the row would keep its previous block, now describing an
answer it did not produce. It is installed as `CREATE OR REPLACE TRIGGER`, which needs **Postgres
14 or newer**. The trigger is scoped to `BEFORE UPDATE OF response_json`, so Postgres decides
whether to even consider it from the statement's own `SET` list, before it looks at any row or
its `WHEN` clause. An ordinary `hit_count`/`last_hit_at` bump never sets `response_json`, so the
hot path skips the trigger entirely, at zero cost — **this is not because the `WHEN` clause is
cheap.** Without the column list, the `WHEN` clause would still run on every hit, and comparing
two equal, unchanged `response_json` values is not free: they are typically stored out-of-line
and compressed, so Postgres would fetch both out of TOAST, decompress them, and `memcmp` the
result, only to conclude "unchanged." The column list is what removes that cost, not the
comparison itself. Like the merge above, this degrades to `NULL` — unknown — and never to a wrong
number. It has one accepted false positive: a writer that replaces the body with a
byte-identical block still loses it, because the trigger cannot tell "same answer" from "no
answer computed."

Together, this makes **a rollback to a pre-`0011` image safe for correctness and lossy for
coverage.** The rolled-back binary can keep writing cache rows; every row it touches loses its
metadata instead of carrying a stale one, and the deployment only pays for it in
`cache.saved_cost.unpriced_hits`, never in a wrong number.

**Two saved-cost totals per run.** A run report can carry two totals. Each total is a
**counterfactual**: it states what the run would have paid without the cache. Both totals are
labelled counterfactual wherever they are rendered.

| run field | content |
|---|---|
| `cache.saved_cost_usd` | only `reported` amounts, authored by the provider |
| `cache.saved_cost_archive_usd` | only `archive_matched` amounts, from an offline-priced seed load |

**Never add the two totals together.** They hold money of different provenance. One combined
figure would mix provider-authored money with archive-matched money.

The report also carries the counts `cache.saved_cost.reported_hits`, `.archive_hits` and
`.unpriced_hits`. These counts state the coverage of each total. A total is `null` only when the
run had no hits of that provenance.

Neither total changes `cost_usd`. A hit still counts as `0` spend in the run cost. **Neither
total is submitted to the leaderboard.**

## The Community Cache Download (OME-1311)

`GET /v1/cache/entries` lets a local engine pull the global cache into its own SQLite gateway,
one page at a time. Spec: `docs/spec/2026-10-15-community-cache.md`.

**Who can call it.** Any authenticated account — not only admins — and never an anonymous
caller (401). The exception is `AIGW_AUTH_MODE=disabled`, which is loopback-only: there every
caller is the anonymous account and may read. The gateway has no public ingress, so in prod the route is reachable only once the
Engine proxies it. There is no feature flag and no setting.

**What crosses.** Rows of `request_cache_entries` only, minus `provider = 'tavily'` rows (their
keys hash the caller's account id) and expired rows. Each row carries the key and prompt hashes,
provider, model, the stored response text, its size, `created_at`, `updated_at`, `expires_at`
and `metadata_json`. `id`, `hit_count` and `last_hit_at` never leave.

**Shape.** NDJSON: a header line (`schema`, `revisions`, and `remaining` when the caller sends
`count=true`), one line per row, a trailer line carrying `next`. Query parameters: `after` (the
previous trailer's cursor), `limit` (1–5,000, default 5,000), `model` (repeatable, exact match on
the stored model name), `count`. Gzip'd when the client accepts it. Pages run in
`(updated_at, key_hash)` order on migration `0015`'s index, so a row written during a pull is
normally reached by the same pull. Two exceptions come with the next pull instead: a write that
commits after the pull's cursor has passed its `updated_at`, and every row of a *replace*
restore, which keeps the archive's `updated_at` (a merge restore stamps the restore time).

**Cost.** Each page is read in batches of at most 100 rows and at most 8 MB of responses (a
size-only query picks the rows, then a second reads exactly those rows), and written to the
response as it goes: memory per request is ~24 MB at most whatever the page size, and no
connection or transaction is held between batches. `next` is null exactly when no eligible row follows the
last key the page scanned (one `exists()` look-ahead per page). On 2026-10-15 prod data (~596k rows),
an unfiltered pull was ~120 pages and ~400–500 MB gzip'd; gzip is the largest gateway cost
(~57 ms per 1,000 rows). `count=true` runs one `count(*)` over the rows after the cursor.

**The write-order invariant.** `updated_at` must change only when a row's content is written (a
live insert or a snapshot restore), never on a hit. A hit that moved it would send that row to
the end of the order, and every pull would re-send it. `test_a_cache_hit_leaves_updated_at_alone`
pins this.

## The Tavily Retrieval Cache (OME-1043/OME-1044)

`POST /v1/retrieval/tavily/cache/lookup` and `.../entries` cache the results of the Runner's
Tavily `web_search` and `web_fetch` calls.

**This gateway never calls Tavily and never holds a Tavily API key.** The Runner keeps both. It
sends a *description* of the retrieval it is about to make, this gateway derives the cache key
from that description itself, and on a miss the Runner pays Tavily and posts the result back.
The key is derived server-side deliberately: a client-supplied key would let two Runner versions
with different normalization silently split or share rows.

**It is always on.** There is no env var, no chart value and no availability gate — unlike the
global response cache above, there is nothing to configure. A runtime store failure is reported
as `X-AIGW-Cache: bypass` with `X-AIGW-Cache-Reason: cache_unavailable`, and the Runner then
calls Tavily exactly as it would have anyway.

**It shares `request_cache_entries` with the response cache.** Rows are told apart by
`provider = 'tavily'`, with `model` holding the tool name (`web_search` / `web_fetch`). No
migration was needed. Consequences for operators:

- **Rows never expire**, the same as the response-cache lane — `expires_at` is NULL. This was a
  deliberate choice of determinism over freshness: a re-run of a benchmark by the same account keys
  *and* answers identically, which is what also lets the tool-loop continuation chat call hit the response
  cache. The cost is that a stale web result can be served indefinitely.
- **The account is part of the key.** The key includes the id of the calling account. A row that
  one account fills is a miss for every other account. Only the same account gets the hit. The
  reason is decision Q30: one account must not be able to poison the results of another account.
  Cross-account sharing stops until the engine has a service identity (FU-1). A caller that
  re-runs with the same account still hits its own rows.
- **Upgrade note (Q30).** After the upgrade, every Tavily row that was written before it is a miss.
  The old rows stay in the table and are never served. Delete them with the per-provider delete
  below. The first re-run of a benchmark after the upgrade pays Tavily again. Because new web
  results can differ, the tool-loop chat calls of that re-run can also miss the response cache.
- With `AIGW_AUTH_MODE=disabled`, every caller is the same anonymous account, so all callers share
  one set of rows. A snapshot moves Tavily rows with their account ids. These rows hit only on a
  gateway that has the same account ids.
- **The exclusion list IS part of the key.** A row filled by a caller with no domain exclusions
  is never served to one that excluded domains, because a cached hit returns an
  already-formatted result string that can no longer be filtered. Do not remove
  `excluded_domains` from the key — it is the only place a benchmark's retrieval policy can be
  honoured.
- **Results are plaintext in the database**, exactly like cached chat responses.

To reset only this lane — after a Tavily behaviour change, or to drop stale pages — use the same
per-provider delete the response cache already documents:

```sql
DELETE FROM request_cache_entries WHERE provider = 'tavily';
```

The next caller re-fills what was removed. Growth is unbounded and unswept, so watch this table
the same way you watch the response-cache rows; `provider` lets you size the two lanes
separately:

```sql
SELECT provider, count(*) AS rows FROM request_cache_entries GROUP BY provider;
```

## Live OpenRouter Model Discovery (OME-972)

`GET /v1/models` lists the models OpenRouter actually serves now, refreshed from its public
catalog (`https://openrouter.ai/api/v1/models`, no credential attached) through a cached
catalog snapshot, held per process (see the replica note below). Default **on**.

- `AIGW_OPENROUTER_LIVE_MODELS=false` restores the static compiled-seed listing with **zero**
  catalog egress. `AIGW_DISCOVERY_ENABLED=false` (the discovery kill switch) silences the
  catalog together with all other discovery traffic.
- **Snapshot-or-fallback:** with a healthy snapshot the listing is the discovered plain
  `vendor/model` ids plus anything explicitly configured in `AIGW_OPENROUTER_DEFAULT_MODELS`
  plus admitted models — compiled defaults absent from the snapshot are not listed, so retired
  models disappear within one TTL. When the catalog is cold or degraded, the listing falls back
  to the compiled/operator seeds, identical to today's static behavior.
- **Degrade ladder:** fresh snapshot (≤5 min) → served from cache; refresh failure → last good
  snapshot serves for up to 1 h (stale window); beyond that → seed fallback. Failed refreshes
  are damped to at most one upstream attempt per 30 s. A failure never evicts the last good
  snapshot, and a partial/malformed/oversized/off-policy catalog read is never cached.
- **Explicit config vs. fallback:** setting `AIGW_OPENROUTER_DEFAULT_MODELS` makes those models
  operator intent — they are listed first and survive every healthy snapshot. Leaving it unset
  means the compiled seeds are only the fallback.
- **Variants are never discovered automatically.** Colon variants (`:free`, `:batch`) and tilde
  aliases (`~`) are excluded from auto-publication; a variant reaches the listing only by
  being configured in `AIGW_OPENROUTER_DEFAULT_MODELS` or by sitting in the compiled seed
  list that the fallback serves (some seeds are `:batch` slugs) — never from the catalog and
  **not** through `POST /v1/models/admit`, which refuses the same shapes. Variants stay
  dispatchable directly whether or not they are listed.
- **`:online` is refused at startup.** Chat dispatch rejects the `:online` suffix
  (`unsupported_model_variant`) because web search is a provider-neutral Gateway parameter, so
  configuring one would publish a model whose every request fails. The settings validator now
  rejects it outright — use the Gateway's own web-search parameter instead.
  **Breaking on upgrade:** a deployment that currently lists a `:online` slug in
  `AIGW_OPENROUTER_DEFAULT_MODELS` fails to start after this change. Scrub the variant from
  the env var before rolling out.
- **Fail-closed catalog parsing.** A catalog page must carry `data`, `links.next` (string or
  null) and a non-negative integer `total_count`, and every row must carry a string `id`; the
  per-page `total_count` must agree across pages and with the number of rows collected. Any
  deviation — one malformed row included — fails the **whole** refresh. Nothing partial or
  salvaged is ever cached as fresh, so an upstream schema drift degrades to the last good
  snapshot (then to seeds) instead of silently publishing a shrunken listing.
- **Refresh latency is paid inline** by whichever request finds the snapshot cold or expired:
  one fetch per catalog page (two pages at the current ~420-model catalog size), hard-bounded
  by a 10 s aggregate deadline across the whole pagination chain. Concurrent callers share that one refresh (single-flight) and all
  receive the same answer; failures are damped to one attempt per 30 s, so an outage costs at
  most one slow request per damping window.
- **Each replica caches independently.** The snapshot is process-local (no shared store), so
  every worker and every replica performs its own refresh and may briefly serve a different
  tier than its peers during an upstream incident. Sizing note: N replicas ⇒ up to N catalog
  fetches per TTL.
- Listing only: discovery never changes what is dispatchable — admission and chat dispatch are
  untouched. Log lines carry counts, reason codes, the upstream HTTP status code, and the
  served tier
  (`tier=fresh|stale|seeds`, logged on change) — never catalog content.
- **A shifting census fails the refresh, by design.** `total_count` must agree across pages,
  and upstream's count does move between page fetches (measured 418 → 419 seconds apart on
  2026-08-25). Such a refresh is rejected as `model_catalog_truncated`, the previous snapshot
  keeps serving, and the next attempt (after 30 s damping) normally succeeds. Fail-safe and
  self-healing, but expect occasional truncation reasons in the logs that are drift, not loss.

## Frozen copy retention sweep (OME-1947)

The frozen copy sweep is a background job in each gateway pod. It deletes the entries of frozen
copies that no run uses again. No user flow starts it. The spec is in
`docs/spec/2026-11-16-frozen-copy-retention/`. The sweep itself is specified in
`docs/spec/2026-11-16-frozen-copy-retention/prd/copy-sweep.md`.

### What the sweep does

- An `open` copy that gets no new entry for the idle time becomes `abandoned`. The idle time
  starts at the newest entry of the copy. For a copy with no entry, it starts when the copy was
  made. The age of the copy is not the rule.
- The sweep sets the status under the row lock of the copy, before it deletes an entry. Under the
  lock, it checks again that the status is `open` and that the copy is still idle.
- Then the sweep deletes the entries in chunks of 500, with a pause of 200 ms between two chunks.
  One run deletes no more entries than its budget.
- The copy row stays. It keeps `swept_at` (the time of the mark), `entries` (the number of
  entries at the mark) and `purged_at` (the time when its last entry was deleted). A copy with no
  entry gets `purged_at` at the mark.
- A seal of an `abandoned` copy changes nothing. It gets `410` with the code
  `frozen_copy_expired` and the state:

  ```json
  {"detail": {"code": "frozen_copy_expired", "state": "abandoned", "message": "…"}}
  ```

  A replay of an `abandoned` copy gets the `404` `frozen_copy_unavailable`, as for an `open` or
  unknown copy (`contracts.md` K3).
- A `sealed` copy that no Score claims (`claimed_at` is empty) becomes `expired` when its period
  ends. The period is `AIGW_FROZEN_COPY_UNCLAIMED_TTL_SECONDS` (default 90 days).
- The period starts at `retention_from` when it is set, else at `sealed_at`. Migration `0019` sets
  `retention_from` to the time of the migration for each copy that is `sealed` at that time. No
  code writes `retention_from` after that. Thus the first copies expire 90 days after the release
  of the expiry rule.
- A claimed copy never expires. Under the row lock, the sweep checks again that the copy is
  `sealed`, has no claim, and is past its period. A claim that commits first wins.
- Then the sweep deletes the entries of the `expired` copy, as for an `abandoned` copy.
- A replay of an `expired` copy, and a read of its provenance
  (`GET /v1/frozen-copies/{id}/provenance`), get `410`:

  ```json
  {"detail": {"code": "frozen_copy_expired", "state": "expired", "message": "the frozen copy expired and its entries were deleted"}}
  ```

  The `410` has no `X-AIGW-Replay` header.
- The first run starts 1 to 5 minutes after the pod starts. The delay is random. Then one run
  starts for each interval. In one pod, a run does not start while a run is in progress.
- Two replicas can run at the same time. A replica and the command can also run at the same
  time. No global lock exists: the row locks keep the runs safe. If a different transaction holds
  the row lock of a copy for more than 2 seconds, the run skips that copy. The next run tries it
  again.
- The purge stops early with the cause `slow` when the mean time of the last 10 chunks is more
  than 5 seconds. It stops with the cause `budget` when it reaches the budget. The next run
  continues the purge.

### No switch

- No setting turns the sweep or a rule off. No setting holds a date. No person approves a list
  before the sweep deletes (owner decisions Q22 and Q23).
- This is also true for a local or development gateway on SQLite.
- The old image has no sweep. A rollback of the image is the only way to stop the sweep (see
  "Rollback and restore" below).

### Settings

| Environment variable | Chart key | Default | Limit | Meaning |
| --- | --- | --- | --- | --- |
| `AIGW_FROZEN_COPY_SWEEP_INTERVAL_SECONDS` | `config.frozenCopySweep.intervalSeconds` | `3600` | ≥ 60 | The time between two periodic runs. |
| `AIGW_FROZEN_COPY_OPEN_IDLE_SECONDS` | `config.frozenCopySweep.openIdleSeconds` | `86400` | > 0 | The idle time. An `open` copy with no new entry for this time becomes `abandoned`. |
| `AIGW_FROZEN_COPY_SWEEP_MAX_ENTRIES` | `config.frozenCopySweep.maxEntries` | `100000` | ≥ 1 | The budget: the most entries that one run deletes. |
| `AIGW_FROZEN_COPY_UNCLAIMED_TTL_SECONDS` | `config.frozenCopyUnclaimedTtlSeconds` | `7776000` | > 0 | The period of a `sealed` copy that no Score claims. After this time, the copy becomes `expired`. |

- If a value is outside its limit, the gateway does not start. The error names the setting.
- **CAUTION:** Keep the idle time above the engine run deadline of 16 hours. A lower value
  abandons the copy of a run that is in progress. That run then reports a partial capture.
- **CAUTION:** A lower period expires copies sooner. Keep the default in production. The rule has
  no switch and no date setting.
- At start, the gateway writes two INFO lines. The first line has the three values of the sweep.
  The second line has the period of the expiry rule:

  ```text
  frozen copy sweep armed (interval_s=3600, open_idle_s=86400, max_entries=100000)
  frozen copy expiry armed (unclaimed_ttl_s=7776000)
  ```

### The command

Run the command in a gateway pod. With no argument, it does a dry run:

```bash
kubectl exec -n <namespace> deploy/<release>-aigateway -- python -m aigateway.frozen_copy_sweep
```

| Arguments | What the command does |
| --- | --- |
| (none) | A dry run at the current database time. It changes nothing. It prints one JSON document with the keys `evaluated_at`, `rules`, `by_account` and `candidates`. The counts under `rules.expired` are the `sealed` copies with no claim whose period ended. |
| `--cutoff <ISO time with a zone>` | A dry run at that time. A future time is allowed. A time with no zone is refused. |
| `--run` | One full pass: mark, then purge up to the budget. This is the same code as one periodic run. It prints the run report as one JSON document, with the fields of the run log record below. |
| `--run --max-entries <n>` | One full pass with a budget of `<n>` entries (1 or more) for this pass only. |

- To see the copies that expire at a later time, give that time to `--cutoff` (for example, the
  time of the release plus 90 days).
- The command refuses `--run` together with `--cutoff`. It refuses `--max-entries` without
  `--run`.
- For `--run`, give `-it` to `kubectl exec`. Then Ctrl-C stops the command in the pod. With no
  terminal, Ctrl-C stops only `kubectl`, and the command continues in the pod.

  ```bash
  kubectl exec -it -n <namespace> deploy/<release>-aigateway -- \
    python -m aigateway.frozen_copy_sweep --run --max-entries 20000
  ```

- Exit status:
  - `0`: done.
  - `2`: bad arguments. Nothing ran.
  - `1`: a failure during the run. The command writes `frozen copy sweep failed: <exception type>`
    to stderr. The changes before the failure stay. Run the command again.

> **WARNING:** Keep the dry-run document in your terminal. Do not paste it into a ticket or a
> channel. The document contains account names (email addresses).

### The run log record

Each run writes one INFO record. The record has counts only. It has no account name and no copy
id. Example:

```text
frozen copy sweep run trigger=periodic marked={"abandoned": 3, "expired": 2} skipped={"abandoned": {}, "expired": {}} entries_purged=1500 copies_completed=5 copies_with_entries=0 purge_stopped=none
```

- `trigger`: `periodic` for the trigger in the pod, `command` for `--run`.
- `marked`: for each rule (the keys are `abandoned` and `expired`), the number of copies that this
  run marked.
- `skipped`: for each rule, the number of copies that this run skipped, for each cause. The
  causes are:
  - `rule no longer true`: under the row lock, the copy was not `open` (for example, a seal came
    first), or the copy got a new entry. For the expiry rule: the copy was not `sealed`, it had a
    claim, or its period did not end.
  - `lock timeout`: a different transaction held the row lock for more than 2 seconds. The next
    run tries the copy again.
  - `newest entry not found`: the copy has entries, but the sweep did not find its newest entry.
    The sweep does not mark the copy.
- `entries_purged`: the number of entries that this run deleted.
- `copies_completed`: the number of copies whose purge this run completed (it set `purged_at`).
- `copies_with_entries`: at the end of the run, the number of marked copies that still have
  entries. The next run continues with them.
- `purge_stopped`: `none`, `budget` or `slow`.

A run that fails writes one ERROR record. The record has the exception type only:

```text
frozen copy sweep run failed trigger=<periodic or command> error=<exception type>
```

The changes before the failure stay. The next interval runs as normal. The sweep has no metric, no
endpoint and no alert. Use these log records.

### The size on disk does not go down

- A delete in Postgres does not give disk space back to the operating system. After autovacuum,
  the table uses the free space again for new rows.
- Azure Database for PostgreSQL cannot reduce the provisioned storage.
- Thus the size of `frozen_copy_entries` on disk does not go down. The proof of success is a
  flat size for some weeks while new copies arrive. After that, the table grows more slowly.
- Do not run `VACUUM FULL`. It locks the table and gives no benefit here.
- A large purge writes WAL and starts autovacuum, which uses the same disk. The budget, the pause
  between chunks and the slow stop spread this load over time.

### Release checks

- `docs/spec/2026-11-16-frozen-copy-retention/test-plan.md` section 5.1 has the release checks
  and their SQL. All the checks are read-only.
- No approval step exists. The first run marks each idle `open` copy 1 to 5 minutes after the pod
  starts.
- Each run deletes up to the budget. To purge faster, do these steps:
  1. In a period of low load, run `--run --max-entries <n>` by hand (see "The command" above).
  2. Watch the p95 latency of `POST /v1/chat/completions` in the gateway traces.
  3. If the p95 latency grows by more than 2 times, stop the command (Ctrl-C). A later run
     continues the purge.

- `test-plan.md` section 5.3 has the release checks of the expiry rule (migration `0019`, the dry
  run with `--cutoff`, the run log record after 90 days). Before the release of the expiry rule, do
  the checks 3 and 4 of section 5.2 in production.

### Rollback and restore

The source is `docs/spec/2026-11-16-frozen-copy-retention/erd.md` section 5.1.

**Downgrade of migration `0019`.** The downgrade drops the column `retention_from` with one
`ALTER TABLE frozen_copies DROP COLUMN retention_from`. Roll back the image to an image with no
expiry rule at the same time. When `0019` is applied again, it stamps each `sealed` copy with the
new time, so each clock starts again. No copy expires earlier. The downgrade does not limit its
wait for the table lock. Do it in a period of low load.

```bash
python -m tortoise -c aigateway.db.TORTOISE_CONFIG downgrade models 0018_frozen_copy_retention
```

**Downgrade of migration `0018`.** The downgrade drops the index on `(status, purged_at)` and the
three columns `claimed_at`, `swept_at` and `purged_at`. Entries that the sweep deleted do not come
back. A rollback of the image does not need this downgrade (see the next paragraph). The chart's
migration Job never runs on `helm rollback`. To downgrade, run this command in a gateway pod of
the current image, just before the rollback of the image:

```bash
python -m tortoise -c aigateway.db.TORTOISE_CONFIG downgrade models 0017_drop_migration_note
```

Between the downgrade and the rollback, each query of the current image on `frozen_copies`
fails. A downgrade to `0017_drop_migration_note` also drops `0019` first.

The downgrade does not limit its wait for the table lock (the same as `0017`). Each `DROP INDEX` and
`DROP COLUMN` waits for a lock that stops each reader of `frozen_copies`. If a long transaction uses
the table, the downgrade waits, and each read of the table waits behind it. Do the downgrade in a
period of low load.

**Rollback of the image, with the new schema kept.**

- The old replay code refuses an `abandoned` copy as "not sealed". This is safe.
- The old seal code seals each copy that is not `sealed`. Thus a seal of a swept copy makes an
  empty `sealed` copy. No run sends a seal 24 hours after its last entry, so this is accepted.
- The old image has no sweep. Nothing is deleted while it runs.
- An image with no expiry rule refuses an `expired` copy on replay as "not sealed" (`404`). It
  expires no copy.

**Restore of the gateway database.**

- The gateway does not migrate at start. Only the migration Job of the chart migrates.
- Until the migration Job runs, each query of the new code on `frozen_copies` fails: capture,
  seal, replay and the sweep.
- Thus run the migration Job first. A `helm upgrade` of the release, with the values of the
  release, runs it (see "Keep the release's values in every upgrade below" in the Migrations
  section).

Do these steps after a restore:

1. Run the migration Job first, if the backup is older than migration `0018` or `0019`.
2. When the gateway is up, run `python -m scoreboard.claim_copies` in a scoreboard pod at once. A
   restore removes each claim that was made after the time of the backup. A copy with no claim that
   is past its period expires at the next run of the sweep, 1 to 5 minutes after the gateway starts.
3. Do the checks of `test-plan.md` section 5.4.

### The claim route

The scoreboard claims the frozen copy of each Score with
`POST /v1/frozen-copies/{copy_id}/claim`. The request has no body. A claim sets `claimed_at` of a
`sealed` copy. The expiry rule keeps a claimed copy (see "What the sweep does" above). The spec
is `docs/spec/2026-11-16-frozen-copy-retention/prd/score-claim.md` and `contracts.md` K4.

| Environment variable | Chart key | Default | Meaning |
| --- | --- | --- | --- |
| `AIGW_FROZEN_COPY_CLAIM_NETWORKS` | `config.frozenCopyClaimNetworks` | empty | The address range of the scoreboard pods, as CIDR networks separated by commas. A peer in this list may call the claim route and no other route. |

- In `cloudflare_headers` mode, the claim route accepts each peer in `AIGW_ALLOWED_NETWORKS` or in
  `AIGW_FROZEN_COPY_CLAIM_NETWORKS`. It has no address list (owner decision 2026-11-25): only the
  services in the cluster reach the gateway, and the NetworkPolicy is the boundary.
- The claim reads no identity. It does not read `X-User-Email`, and the header does not change
  the answer.
- A claim makes no account row.

The answers of the route:

| Case | Answer |
| --- | --- |
| `sealed` copy, first claim | `200` with `id`, `status: "sealed"`, `claimed_at` (UTC) and `already: false` |
| `sealed` copy, claimed before | `200` with the first `claimed_at` and `already: true` |
| `open` copy | `409`, `detail.code` is `frozen_copy_not_sealed` |
| `abandoned` or `expired` copy | `410`, `detail.code` is `frozen_copy_expired`, `detail.state` is the status |
| unknown or malformed copy id | `404`, `detail.code` is `frozen_copy_not_found` |
| `cloudflare_headers` mode, peer in neither `AIGW_ALLOWED_NETWORKS` nor `AIGW_FROZEN_COPY_CLAIM_NETWORKS` | `403` |
| `jwt` mode | `503` |
| `disabled` mode (loopback only) | the call is accepted |

You can send a claim again at any time. A claim changes no copy that is not `sealed`. The first
claim of a copy writes one INFO record:

```text
frozen copy claimed copy=<copy id>
```

**The network.** The scoreboard is in a different namespace. Add one element to
`networkPolicy.allowFrom` that has the namespace selector and the pod selector of the scoreboard
together (see "Who may connect" in `charts/aigateway/README.md`). Do not use
`networkPolicy.clientPodNames`: that list is for one namespace only. Also set
`config.frozenCopyClaimNetworks` (`AIGW_FROZEN_COPY_CLAIM_NETWORKS`) to the address range of the
scoreboard pods. Do not add that range to `config.allowedNetworks` (`AIGW_ALLOWED_NETWORKS`): a
peer in that list may name any user in `X-User-Email` on every authenticated route.

```yaml
networkPolicy:
  allowFrom:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: scoreboard
      podSelector:
        matchLabels:
          app.kubernetes.io/name: scoreboard
```

**Check before the scoreboard gets its gateway URL** (step 1 of
`docs/spec/2026-11-16-frozen-copy-retention/test-plan.md` section 5.2). From a scoreboard pod,
send a claim for a random UUID to the gateway URL. The request has no `X-User-Email` header:

```bash
kubectl exec -n <scoreboard namespace> deploy/<scoreboard deployment> -- python -c \
  "import httpx, uuid; r = httpx.post('<gateway URL>/v1/frozen-copies/' + str(uuid.uuid4()) + '/claim'); print(r.status_code, r.text)"
```

The answer must be `404` with `detail.code` `frozen_copy_not_found`. This shows that the URL, the
NetworkPolicy and the network lists are correct. A `403`, a `503` or a connect timeout shows a
fault in one of them.

### After an event that can remove claims

`docs/spec/2026-11-16-frozen-copy-retention/test-plan.md` section 5.4 has the advice for such an
event. A restore of the gateway database removes each claim that was made after the time of the
backup. With the expiry rule, a copy that lost its claim and is past its period expires at the
next run of the sweep. Do the steps of section 5.4 at once: the migration Job first (see "Restore
of the gateway database" above), then `python -m scoreboard.claim_copies` in a scoreboard pod.

## Case-file memory is sized from the pod's memory limit (OME-2004)

At startup the gateway reads its container's memory limit (cgroup v2 `/sys/fs/cgroup/memory.max`,
which `resources.limits.memory` sets) and derives two values from it. It logs one line saying which
limit it saw, both values, and where each came from (`env`, `derived from the memory limit`,
`derived from the memory total`, `default`).

| Value | Env override | Derived as | 512 Mi pod | 2 Gi pod |
|---|---|---|---|---|
| Case-file memory total | `AIGW_BLOB_MEMORY_MAX_BYTES` | limit − 274,870,912 − 10% of the limit above 512 Mi (so 262,000,000 at 512 Mi, plus 0.9 of every byte above it) | 262,000,000 | 1,711,551,462 |
| Dispatch budget | `AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES` | total / 7.7, at least 40,000,000 | 40,000,000 | 222,279,410 |
| File store cap | `AIGW_BLOB_STORE_MAX_BYTES` | **fixed, not derived** | 40,100,000 | 40,100,000 |
| Upload in-flight cap | `AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES` | **fixed, not derived** | 60,000,000 | 60,000,000 |

- **An env value always wins**, even one equal to the default. Set both to pin a pod to fixed values.
- **No readable limit** (no `memory.max`, a cgroup v1 node, or `max`) keeps 262,000,000 / 40,000,000.
- **A limit above the node's physical memory** is clamped to the physical memory, with a warning.
- **The limit is read once, at startup.** A changed limit (a values edit, a VPA resize in place)
  applies after the pod restarts.
- **Startup refusal:** a pod limit under **535,872,960 bytes** (just over 511 Mi, so **512Mi** is the
  smallest whole-MiB limit that starts) fails with
  `MemoryLimitTooSmallError`, because the derived total could not hold one call at the 30,000,000-byte
  resolved-size cap with its file. Give the pod more memory, or set `AIGW_BLOB_MEMORY_MAX_BYTES`
  explicitly. The chart's 512 Mi default clears the floor by 997,952 bytes.
- Raising `AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES` raises that floor (50,000,000 → a total of at least
  435,002,048, so a limit of at least 729,095,410, written **696Mi**; above 512 Mi the 10% headroom
  counts too). The refusal names both numbers. The startup check runs on the values the pod
  derives, so a 2 Gi pod starts with only the cap raised.
- **A bigger pod stores no more files.** The file store keeps at most 40,100,000 bytes of uploaded
  files (about two of the largest) whatever the limit, so a call whose files together are over it
  cannot have them all stored at once. Raising the resolved-size cap past that needs
  `AIGW_BLOB_STORE_MAX_BYTES` raised too.
- Only the gateway's own process (the image's `aigateway` command, or `uvicorn aigateway.main:app`)
  reads the limit. The Client SDK's local runtime embeds the gateway beside the Engine and the
  scoreboard, so it keeps the defaults, and its real-memory guard is off (OME-2004 PR 4).

## Operations Notes

- The container listens on `0.0.0.0:9105` and exposes `/healthz`.
- `publicUrl` sets `AIGATEWAY_PUBLIC_URL`, which is used for hosted OAuth callback URLs.
- The migration Job uses the same image and database Secret as the app Deployment.
- The demo DB PVC owns the database state; deleting it deletes the database.
- The Helm chart enables the global response cache by default; it stores plaintext responses and
  has no expiry. Set `config.requestCache.enabled=false` to opt out (see The Global Response Cache).
- CNPG, backups, PodMonitor, and SigNoz/Prometheus integration are follow-up infrastructure work.

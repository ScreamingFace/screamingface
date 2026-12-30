{{/*
Name helpers + k8s recommended labels (app.kubernetes.io/*) — spec §9 / docs/protocol.md §9.
*/}}

{{- define "screamingface-engine.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "screamingface-engine.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name (include "screamingface-engine.name" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Recommended labels MINUS `component` — shared by every helper that fixes a `component` value
(`labels` fixes `control-plane`), so a label added or
changed here reaches every call site from one place instead of several near-identical blocks
that can silently drift apart. Uses the RELEASE's own `instance` — object metadata is not a
selector, so `kubectl get -l app.kubernetes.io/instance=<release>` finds every object the
release owns.
*/}}
{{- define "screamingface-engine.labelsBase" -}}
helm.sh/chart: {{ include "screamingface-engine.chart" . }}
{{ include "screamingface-engine.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: screamingface
{{- end -}}

{{/* Common labels: k8s recommended set (name/instance/version/managed-by/part-of) + chart. */}}
{{- define "screamingface-engine.labels" -}}
{{ include "screamingface-engine.labelsBase" . }}
app.kubernetes.io/component: control-plane
{{- end -}}

{{/* Selector labels: the immutable identity subset (name + instance). */}}
{{- define "screamingface-engine.selectorLabels" -}}
app.kubernetes.io/name: {{ include "screamingface-engine.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "screamingface-engine.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "screamingface-engine.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{/*
The runner pool's ServiceAccount (OME-1931, spec D6). Off: the App's account, as before. On: the
runner's own account, `<fullname>-runner` unless `runnerPool.serviceAccount.name` is set - the
platform binds the pod-patch Role to it, never to the App's.
*/}}
{{- define "screamingface-engine.runnerServiceAccountName" -}}
{{- if .Values.runnerPool.deletionCost.enabled -}}
{{- default (printf "%s-runner" (include "screamingface-engine.fullname" .)) .Values.runnerPool.serviceAccount.name -}}
{{- else -}}
{{- include "screamingface-engine.serviceAccountName" . -}}
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.image" -}}
{{- printf "%s:%s" .Values.image.repository (default .Chart.AppVersion .Values.image.tag) -}}
{{- end -}}

{{/*
Runner pool pods use the benchmark image, which layers private grading assets onto the matching
control-plane release. Deriving both repository and tag keeps mirrors and upgrades paired; an
operator may override either value when their registry uses a different naming convention.
*/}}
{{- define "screamingface-engine.runnerImage" -}}
{{- $repo := .Values.runner.image.repository | default (printf "%s-benchmark" .Values.image.repository) -}}
{{- $tag := .Values.runner.image.tag | default (default .Chart.AppVersion .Values.image.tag) -}}
{{- printf "%s:%s" $repo $tag -}}
{{- end -}}

{{/*
Where the App reaches NATS.

WHY a helper and not a plain value: the previous default hardcoded `nats://screamingface-engine-nats:4222`,
which only resolves when the release happens to be named `screamingface-engine` — the subchart's Service is
`<release>-nats`. Enabling the subchart under any other release name pointed the App at a Service
that does not exist, and nothing caught it until a live connect failed.

We deliberately do NOT derive this from the subchart's own `nats.fullname` helper: that reaches
into another chart's private template names and breaks on a dependency bump. Instead the operator
states the Service name once (`nats.fullnameOverride`) and this fails at render time — at
`helm install`, not on the first publish — if neither source is present.
*/}}
{{- define "screamingface-engine.natsUrl" -}}
{{- if .Values.config.natsUrl -}}
{{- .Values.config.natsUrl -}}
{{- else if .Values.nats.enabled -}}
{{- $n := required "nats.fullnameOverride is required when nats.enabled=true (it fixes the Service name this URL is built from) — or set config.natsUrl explicitly" .Values.nats.fullnameOverride -}}
{{- printf "nats://%s:4222" $n -}}
{{- else -}}
{{- fail "config.natsUrl is required when nats.enabled=false — the App has no bus to reach otherwise" -}}
{{- end -}}
{{- end -}}

{{/*
DEC-2 / DC-D1 (uniform executor PRD 05): the node tier is gone, and `values.schema.json` stubs
`node` to a bare, permissive description so a leftover `node:` block passes schema validation
instead of failing with `additionalProperties` noise. This is the clear failure in its place —
included at the top of `configmap.yaml`, the one template that always renders, so ANY values
file that still sets `node` (any key under it, not only `node.enabled`) fails the render with a
message naming the change and pointing at the plan, rather than being silently ignored.
*/}}
{{- define "screamingface-engine.nodeTierRemoved" -}}
{{- if hasKey .Values "node" -}}
{{- fail "node: the node tier was removed — mount calls run as direct runs on the runner pool (apps/screamingface-engine/docs/plans/uniform-executor/prd/05-node-tier-decommission.md). Delete the node: block from your values." -}}
{{- end -}}
{{- end -}}

{{/* Name of the Secret holding the JWT signing secret (created here or supplied). */}}
{{- define "screamingface-engine.authSecretName" -}}
{{- if .Values.auth.create -}}
{{- include "screamingface-engine.fullname" . -}}
{{- else -}}
{{- required "auth.existingSecret is required when auth.create is false" .Values.auth.existingSecret -}}
{{- end -}}
{{- end -}}

{{/*
Name of the Secret holding the Tavily web-tools key. An `existingSecret` wins (bring-your-own,
the prod shape); otherwise the chart creates `<fullname>-tavily` from `tavily.apiKey`.
Only referenced when `tavily.enabled` — the pool's pods name this Secret in their env and the
App never reads it.
*/}}
{{- define "screamingface-engine.tavilySecretName" -}}
{{- if .Values.tavily.existingSecret -}}
{{- .Values.tavily.existingSecret -}}
{{- else -}}
{{- printf "%s-tavily" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The Secret holding the object-storage secret access key (OME-929).

`artifactStorage.s3.existingSecret` wins when set (the prod shape — created out-of-band or by an
External Secrets / Sealed Secrets flow); otherwise the chart creates `<fullname>-artifact-storage`.

INVARIANT: attached by `envFrom.secretRef` to BOTH the App Deployment and the runner pool, which
injects each key under its OWN name — so the key MUST be `URL4_CLOUD_ARTIFACT_S3_SECRET_KEY`, the
variable both halves read. Unlike the Tavily Secret, the App reads this one too: it is the read
side of the hand-off.
*/}}
{{/*
The Secret carrying OTEL_EXPORTER_OTLP_HEADERS — an operator's own when supplied, else the
chart's. Same shape as the Tavily and artifact-storage helpers, so `existingSecret` means the
same thing everywhere in this chart.
*/}}
{{- define "screamingface-engine.tracingSecretName" -}}
{{- if .Values.tracing.existingSecret -}}
{{- .Values.tracing.existingSecret -}}
{{- else -}}
{{- printf "%s-tracing" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
Whether the App and the pool should attach a tracing Secret at all. Distinct from `tracing.enabled`:
headers are OPTIONAL (an in-cluster collector needs no credential), so enabling tracing must
not by itself reference a Secret that will never be created — an unresolvable `envFrom` stops
the App or the pool from starting, turning "I forgot the credential I did not need" into an outage.
*/}}
{{- define "screamingface-engine.tracingHasSecret" -}}
{{- if and .Values.tracing.enabled (or .Values.tracing.existingSecret .Values.tracing.headers) -}}
true
{{- end -}}
{{- end -}}

{{/*
The OTLP span-export keys (OME-1131), rendered into BOTH ConfigMaps: the runner pool's
(`url4.run` and the run's waterfall) and the App's (the control-plane `url4.accept` span,
OME-1218). Emits nothing when `tracing.enabled` is false.

INVARIANT: one source, two renderings. `url4.run` names the App's `url4.accept` span as its
parent, so the two halves must export to the same collector under the same Resource — a key
that reached only one half would leave the other's spans dangling or absent. That is exactly
how the App ran without an exporter on dev: these keys lived in the runner ConfigMap alone, so
`load_span_sink(os.environ)` returned None in the App, no accept span existed, and `url4.run`
adopted the caller's never-exported span as its parent.

WHY a helper and not `envFrom` of the runner ConfigMap on the App: that ConfigMap is the
pool's whole deploy-time env (AIGATEWAY_*, the Runner's own URL4_CLOUD_* names); the App must
receive the tracing keys only.

The credential (OTEL_EXPORTER_OTLP_HEADERS) is NOT here — it travels by Secret; each
Deployment attaches it under `screamingface-engine.tracingHasSecret`.
*/}}
{{- define "screamingface-engine.tracingEnv" }}
  {{- if .Values.tracing.enabled }}
  {{- if not .Values.tracing.endpoint }}
  {{- fail "tracing.enabled requires tracing.endpoint — an enabled exporter with no endpoint starts an App and a pool that silently export nothing, and that state has no runtime symptom" }}
  {{- end }}
  # OTLP span export (OME-1131). These are OpenTelemetry's OWN specified variable names, read
  # by the SDK rather than by our code, which is why they are not `URL4_CLOUD_*`: an operator's
  # existing OTel knowledge transfers, and no vocabulary was invented here.
  #
  # The ENDPOINT is not a credential and belongs in the ConfigMap; the HEADERS are nothing but
  # a credential and travel by Secret (`secret-tracing.yaml`): a ConfigMap is readable with `get`.
  OTEL_EXPORTER_OTLP_ENDPOINT: {{ .Values.tracing.endpoint | quote }}
  {{- with .Values.tracing.serviceName }}
  # WHY gated on a non-empty value, like URL4_CLOUD_ARTIFACTS_DIR above: rendering "" would
  # OVERRIDE the code's default with an empty service name, and a blank `service.name` in a
  # tracing backend is indistinguishable from an unconfigured service. Omitting the key lets
  # the documented default apply.
  OTEL_SERVICE_NAME: {{ . | quote }}
  {{- end }}
  # FEATURE (OME-1190): defaults to the release NAMESPACE, so a preview environment's spans are
  # distinguishable from dev's. They would otherwise be identical — a direct OTLP export carries
  # the app's OWN Resource, and the k8s collector's namespace enrichment applies to the LOGS it
  # scrapes, not to spans an app posts itself.
  #
  # WHY here and not in `values.yaml`: Helm does not template values files, so
  # `{{ `{{ .Release.Namespace }}` }}` written there renders as that literal string and every
  # service reports the template source as its environment.
  #
  # Unlike OTEL_SERVICE_NAME above, this is NOT gated on a non-empty value: the chart knows
  # something the code cannot — which namespace it is being installed into — so it has a
  # meaningful default to supply rather than an empty one to avoid.
  OTEL_RESOURCE_ATTRIBUTES: {{ .Values.tracing.resourceAttributes | default (printf "deployment.environment=%s" .Release.Namespace) | quote }}
  {{- end }}
{{- end }}

{{- define "screamingface-engine.artifactSecretName" -}}
{{- if .Values.artifactStorage.s3.existingSecret -}}
{{- .Values.artifactStorage.s3.existingSecret -}}
{{- else -}}
{{- printf "%s-artifact-storage" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
Name of the Secret holding the shared artifact-signing key (OQ-3.2). An `existingSecret` wins
(the prod shape — created out-of-band or by an External Secrets / Sealed Secrets flow);
otherwise the chart creates `<fullname>-artifact-signing`. The App both signs a mount result's
303 with it and verifies it on fetch (uniform executor PRD 05, DC-D3).
*/}}
{{/*
Whether the App holds an artifact-signing key (uniform executor PRD 05, DC-D3): a key or an
existing Secret is configured. The App signs the 303 of a mount result over 1 MiB with it; with
neither, such a result is streamed inline and counted (MC-D9).
*/}}
{{- define "screamingface-engine.artifactSigningConfigured" -}}
{{- if or .Values.artifactSigning.signingKey .Values.artifactSigning.existingSecret -}}true{{- end -}}
{{- end -}}

{{- define "screamingface-engine.artifactSigningSecretName" -}}
{{- if .Values.artifactSigning.existingSecret -}}
{{- .Values.artifactSigning.existingSecret -}}
{{- else -}}
{{- printf "%s-artifact-signing" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The checksum the App's `checksum/artifact-signing` pod annotation keys on (review round #2).

It hashes the KEY'S SOURCE: `artifactSigning.signingKey` when pinned, else
`artifactSigning.existingSecret`'s NAME (rotating that Secret's contents out-of-band is the
operator's own concern, same as any other `existingSecret`). The annotation renders only when
one of the two is set (`artifactSigningConfigured`); the chart never generates a key (DC-D3).
*/}}
{{- define "screamingface-engine.artifactSigningChecksum" -}}
{{- if .Values.artifactSigning.signingKey -}}
{{- .Values.artifactSigning.signingKey | sha256sum -}}
{{- else -}}
{{- .Values.artifactSigning.existingSecret | sha256sum -}}
{{- end -}}
{{- end -}}

{{/*
FEATURE (hosted BYOM, OME-1770): the one private world config both pod templates read.
`worldConfigEnabled` validates `worldConfig` and answers "true" when a source is set; every other
helper below renders one piece of the wiring, and BOTH Deployments include the same helpers, so
the App and the pool cannot drift apart.
*/}}
{{- define "screamingface-engine.worldConfigEnabled" -}}
{{- $world := .Values.worldConfig -}}
{{- if and $world.existingConfigMap $world.existingSecret -}}
{{- fail "worldConfig: set only one of existingConfigMap or existingSecret" -}}
{{- end -}}
{{- if or $world.existingConfigMap $world.existingSecret -}}
{{- if not $world.key -}}
{{- fail "worldConfig.key must name the world config file inside the source" -}}
{{- end -}}
{{- if not (regexMatch "^[A-Za-z0-9._:+=-]{1,128}$" (toString $world.contentChecksum)) -}}
{{- fail "worldConfig.contentChecksum is required with a source: the file's content revision, 1-128 characters from A-Z a-z 0-9 . _ : + = -" -}}
{{- end -}}
true
{{- else if $world.contentChecksum -}}
{{- fail "worldConfig.contentChecksum is set but there is no source: set existingConfigMap or existingSecret" -}}
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.worldConfigDir" -}}
/etc/screamingface-engine/world
{{- end -}}

{{- define "screamingface-engine.worldConfigPath" -}}
{{ include "screamingface-engine.worldConfigDir" . }}/url4.toml
{{- end -}}

{{- define "screamingface-engine.worldConfigEnv" -}}
- name: URL4_RUNNER_CONFIG
  value: {{ include "screamingface-engine.worldConfigPath" . | quote }}
{{- end -}}

{{/*
INVARIANT (OME-1770 review): a running pod never sees the file change. The kubelet live-updates a
projected ConfigMap or Secret directory, so a cold child could read a newer file than its pod's
warm child and the App; a `subPath` mount is never updated, and a new revision reaches a pod only
through the rollout `contentChecksum` starts.
*/}}
{{- define "screamingface-engine.worldConfigMount" -}}
- name: world-config
  mountPath: {{ include "screamingface-engine.worldConfigPath" . | quote }}
  subPath: url4.toml
  readOnly: true
{{- end -}}

{{/*
INVARIANT (OME-1770 review): `podAnnotations` renders after the chart's own keys on both pod
templates, so a user key of the same name would silently replace the world-config revision and a
changed file would roll nothing. Renders nothing; refuses the render instead.
*/}}
{{- define "screamingface-engine.guardPodAnnotations" -}}
{{- if hasKey (.Values.podAnnotations | default dict) "checksum/world-config" -}}
{{- fail "podAnnotations must not set checksum/world-config: the chart writes it from worldConfig.contentChecksum" -}}
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.worldConfigVolume" -}}
- name: world-config
  {{- if .Values.worldConfig.existingSecret }}
  secret:
    secretName: {{ .Values.worldConfig.existingSecret | quote }}
  {{- else }}
  configMap:
    name: {{ .Values.worldConfig.existingConfigMap | quote }}
  {{- end }}
    items:
      - key: {{ .Values.worldConfig.key | quote }}
        path: url4.toml
{{- end -}}

{{/*
Where the object store lives. Explicit `artifactStorage.s3.endpointUrl` wins; otherwise, with the
bundled instance enabled, its in-cluster Service. Failing render is deliberate: an empty endpoint
would leave the App to refuse startup with a less specific message than this one.
*/}}
{{- define "screamingface-engine.artifactEndpointUrl" -}}
{{- if .Values.artifactStorage.s3.endpointUrl -}}
{{- .Values.artifactStorage.s3.endpointUrl -}}
{{- else if .Values.garage.enabled -}}
{{- printf "http://%s-garage:3900" (include "screamingface-engine.fullname" .) -}}
{{- else -}}
{{- fail "artifactStorage.backend=s3 needs either artifactStorage.s3.endpointUrl or garage.enabled=true" -}}
{{- end -}}
{{- end -}}

{{/*
The run blob store's backend (OME-1540; #1603 review, owner decision 2026-11-03).
`blobs.storage.backend: ""` takes the SAME backend as `artifactStorage.backend` — the same KIND
of store, never the same store: every blob setting below points at its own directory, bucket,
endpoint and Secret.
*/}}
{{- define "screamingface-engine.blobBackend" -}}
{{- $backend := .Values.blobs.storage.backend | default .Values.artifactStorage.backend -}}
{{- if not (has $backend (list "filesystem" "s3")) -}}
{{- fail (printf "blobs.storage.backend resolved to %q; it must be filesystem or s3" $backend) -}}
{{- end -}}
{{- $backend -}}
{{- end -}}

{{/*
Whether the chart renders its SECOND bundled Garage for blobs: an s3 blob backend with no
endpoint of the operator's own. That is the default S3 shape, so blobs and results land on two
Garages with two volumes — a full blob volume fails uploads and nothing else.
*/}}
{{- define "screamingface-engine.blobGarageEnabled" -}}
{{- if and (eq (include "screamingface-engine.blobBackend" .) "s3") (not .Values.blobs.storage.s3.endpointUrl) -}}
true
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.blobEndpointUrl" -}}
{{- if .Values.blobs.storage.s3.endpointUrl -}}
{{- .Values.blobs.storage.s3.endpointUrl -}}
{{- else -}}
{{- printf "http://%s-garage-blobs:3900" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The Secret holding the blob store's key pair. Same shape as `artifactSecretName`: an
`existingSecret` wins, else the chart creates `<fullname>-blob-storage`.
INVARIANT: its keys are `URL4_CLOUD_BLOB_S3_ACCESS_KEY` / `URL4_CLOUD_BLOB_S3_SECRET_KEY` —
distinct from the artifact pair, so the two `envFrom` Secrets on one pod cannot shadow each other.
*/}}
{{- define "screamingface-engine.blobSecretName" -}}
{{- if .Values.blobs.storage.s3.existingSecret -}}
{{- .Values.blobs.storage.s3.existingSecret -}}
{{- else -}}
{{- printf "%s-blob-storage" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The blob store's key pair as two NAMED env entries (OME-1540), for the App and the runner pool.
Empty unless the blob backend is s3.

WHY `secretKeyRef` and not `envFrom` like the artifact pair: the chart's blob Secret also carries
`GARAGE_RPC_SECRET` for the bundled blob Garage. `envFrom` would hand that cluster secret to every
App and runner process; naming the two keys keeps it on the Garage pod alone.
*/}}
{{- define "screamingface-engine.blobCredentialEnv" -}}
{{- if eq (include "screamingface-engine.blobBackend" .) "s3" }}
- name: URL4_CLOUD_BLOB_S3_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "screamingface-engine.blobSecretName" . }}
      key: URL4_CLOUD_BLOB_S3_ACCESS_KEY
- name: URL4_CLOUD_BLOB_S3_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "screamingface-engine.blobSecretName" . }}
      key: URL4_CLOUD_BLOB_S3_SECRET_KEY
{{- end }}
{{- end -}}

{{/*
The run-results store's backend (E5 P2 spec D9a): "s3" with Runs on (`database.existingSecret`),
"" with Runs off. Runs on with no store FAILS the render, because every run the Engine's driver
starts writes its result there, and a Run's context lives there too.
*/}}
{{- define "screamingface-engine.runResultsBackend" -}}
{{- if .Values.database.existingSecret -}}
{{- if ne (.Values.runResults.storage.backend | default "") "s3" -}}
{{- fail "database.existingSecret turns Runs on, which needs a run-results store: set runResults.storage.backend to s3 (the bundled Garage, or your own bucket in runResults.storage.s3.endpointUrl)" -}}
{{- end -}}
s3
{{- end -}}
{{- end -}}

{{/*
Whether the chart renders its THIRD bundled Garage, for run results: Runs on, with no endpoint of
the operator's own. A volume of its own, as the blob store has, so a full results volume fails
driver-started runs and nothing else.
*/}}
{{- define "screamingface-engine.runResultsGarageEnabled" -}}
{{- if and (eq (include "screamingface-engine.runResultsBackend" .) "s3") (not .Values.runResults.storage.s3.endpointUrl) -}}
true
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.runResultsEndpointUrl" -}}
{{- if .Values.runResults.storage.s3.endpointUrl -}}
{{- .Values.runResults.storage.s3.endpointUrl -}}
{{- else -}}
{{- printf "http://%s-garage-run-results:3900" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The Secret holding the App's run-results key pair: an `existingSecret` wins, else the chart creates
`<fullname>-run-results-storage`. INVARIANT: its keys are `URL4_CLOUD_RUN_RESULTS_S3_*`, distinct
from the artifact and blob pairs.
*/}}
{{/*
The Secret holding the key that seals each Run's owner email (E5 P2 spec R16): the operator's
`database.emailKey.existingSecret`, else the one the chart generates (`secret-run-email-key.yaml`).
*/}}
{{- define "screamingface-engine.runEmailKeySecretName" -}}
{{- if .Values.database.emailKey.existingSecret -}}
{{- .Values.database.emailKey.existingSecret -}}
{{- else -}}
{{- printf "%s-run-email-key" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The key in that Secret: the operator's `existingSecretKey` in their own Secret; in the one the
chart generates, always `URL4_CLOUD_RUN_EMAIL_KEY` (#1759 review round 4).
*/}}
{{- define "screamingface-engine.runEmailKeySecretKey" -}}
{{- if .Values.database.emailKey.existingSecret -}}
{{- .Values.database.emailKey.existingSecretKey -}}
{{- else -}}
URL4_CLOUD_RUN_EMAIL_KEY
{{- end -}}
{{- end -}}

{{/*
The capability IDs this release recognizes, and the IDs each dependent one requires, as JSON.
INVARIANT: equal to `RECOGNIZED_CAPABILITY_IDS` and `_CAPABILITY_DEPENDENCIES` in the Engine's
`config.py`; `.github/scripts/engine_prepared_inputs.py` parses both sides and compares them.
*/}}
{{- define "screamingface-engine.recognizedCapabilities" -}}
[
  "classify-frozen-copy-v1",
  "router-input-ref-v1",
  "router-placement-v1",
  "router-v1",
  "syfthub-source-v1"
]
{{- end -}}

{{- define "screamingface-engine.capabilityDependencies" -}}
{
  "classify-frozen-copy-v1": ["router-v1"],
  "router-input-ref-v1": ["router-v1"],
  "router-placement-v1": ["router-v1"]
}
{{- end -}}

{{/*
Refuses an advertisement the App would refuse at startup. Renders nothing.
WHY duplicates and unknown IDs again after `values.schema.json`: an install may skip the schema.
WHY the list check: Helm drops a value set to null, which would render as `null`.
*/}}
{{- define "screamingface-engine.validateAdvertisedCapabilities" -}}
{{- $ids := .Values.config.advertisedCapabilities -}}
{{- if not (kindIs "slice" $ids) -}}
{{- fail "config.advertisedCapabilities must be a list of capability IDs; [] advertises nothing" -}}
{{- end -}}
{{- if ne (len $ids) (len (uniq $ids)) -}}
{{- fail (printf "config.advertisedCapabilities names a capability ID twice: %s" (toJson $ids)) -}}
{{- end -}}
{{- $recognized := include "screamingface-engine.recognizedCapabilities" . | fromJsonArray -}}
{{- $dependencies := include "screamingface-engine.capabilityDependencies" . | fromJson -}}
{{- range $id := $ids -}}
{{- if not (has $id $recognized) -}}
{{- fail (printf "config.advertisedCapabilities: unknown capability ID %v; this release recognizes %s" $id (join ", " $recognized)) -}}
{{- end -}}
{{- range $base := (get $dependencies $id | default list) -}}
{{- if not (has $base $ids) -}}
{{- fail (printf "config.advertisedCapabilities: %s requires %s" $id $base) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if and (has "router-input-ref-v1" $ids) (not .Values.preparedInputs.fleetEnabled) -}}
{{- fail "config.advertisedCapabilities: router-input-ref-v1 requires preparedInputs.fleetEnabled=true; turn the fleet switch on for every App first" -}}
{{- end -}}
{{- end -}}

{{/*
Refuses a prepared-inputs block the App could not start on. Renders nothing.
WHY `grantKey.existingSecret` with the switch off is accepted, as `database.emailKey` is with Runs
off: a rollback turns the switch off alone, and the unused Secret then reaches no pod.
*/}}
{{- define "screamingface-engine.validatePreparedInputs" -}}
{{- $prepared := .Values.preparedInputs -}}
{{- if and $prepared.fleetEnabled (not .Values.database.existingSecret) -}}
{{- fail "preparedInputs.fleetEnabled=true requires database.existingSecret: the App claims root topics in the Runs database and refuses to start without one" -}}
{{- end -}}
{{- if and $prepared.grantKey.existingSecret (not $prepared.grantKey.existingSecretKey) -}}
{{- fail "preparedInputs.grantKey.existingSecretKey must name the key inside preparedInputs.grantKey.existingSecret" -}}
{{- end -}}
{{- end -}}

{{/*
The Secret holding the prepared input grant key: the operator's
`preparedInputs.grantKey.existingSecret`, else the one the chart generates
(`secret-prepared-input-grant-key.yaml`).
*/}}
{{- define "screamingface-engine.preparedInputGrantKeySecretName" -}}
{{- if .Values.preparedInputs.grantKey.existingSecret -}}
{{- .Values.preparedInputs.grantKey.existingSecret -}}
{{- else -}}
{{- printf "%s-prepared-input-grant-key" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The key in that Secret: the operator's `existingSecretKey` in their own Secret; in the one the
chart generates, always `URL4_CLOUD_PREPARED_INPUT_GRANT_KEY`.
*/}}
{{- define "screamingface-engine.preparedInputGrantKeySecretKey" -}}
{{- if .Values.preparedInputs.grantKey.existingSecret -}}
{{- .Values.preparedInputs.grantKey.existingSecretKey -}}
{{- else -}}
URL4_CLOUD_PREPARED_INPUT_GRANT_KEY
{{- end -}}
{{- end -}}

{{- define "screamingface-engine.runResultsSecretName" -}}
{{- if .Values.runResults.storage.s3.existingSecret -}}
{{- .Values.runResults.storage.s3.existingSecret -}}
{{- else -}}
{{- printf "%s-run-results-storage" (include "screamingface-engine.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
The runner pool's: a key that may only write (spec §8), else the App's.
*/}}
{{- define "screamingface-engine.runResultsPoolSecretName" -}}
{{- .Values.runResults.storage.s3.poolExistingSecret | default (include "screamingface-engine.runResultsSecretName" .) -}}
{{- end -}}

{{/*
A run-results key pair as two NAMED env entries, from the Secret named by the context string.
WHY `secretKeyRef` and not `envFrom`: the chart's Secret also carries `GARAGE_RPC_SECRET`, which
must reach the Garage pod alone, as for the blob store.
*/}}
{{- define "screamingface-engine.runResultsKeyEnv" }}
- name: URL4_CLOUD_RUN_RESULTS_S3_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: URL4_CLOUD_RUN_RESULTS_S3_ACCESS_KEY
- name: URL4_CLOUD_RUN_RESULTS_S3_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: URL4_CLOUD_RUN_RESULTS_S3_SECRET_KEY
{{- end -}}

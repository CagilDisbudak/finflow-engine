{{/* Common labels. / Ortak etiketler. */}}
{{- define "finflow.labels" -}}
app.kubernetes.io/part-of: finflow
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{- define "finflow.image" -}}
{{ .root.Values.image.registry }}/{{ .name }}:{{ .root.Values.image.tag }}
{{- end }}

{{- define "finflow.secretName" -}}
{{ default "finflow-secrets" .Values.secrets.existingSecret }}
{{- end }}

{{- define "finflow.kafkaBootstrap" -}}
{{- if eq .Values.profile "operators" }}finflow-kafka-kafka-bootstrap:9092{{ else }}kafka:9092{{ end }}
{{- end }}

{{- define "finflow.pullSecrets" -}}
{{- with .Values.image.pullSecrets }}
imagePullSecrets:
{{- range . }}
  - name: {{ . }}
{{- end }}
{{- end }}
{{- end }}

{{/* Database host per profile: one bundled server or one CloudNativePG cluster per service. */}}
{{- define "finflow.dbHost" -}}
{{- if eq .root.Values.profile "operators" }}finflow-{{ .name }}-db-rw{{ else }}postgres{{ end }}
{{- end }}

{{/*
Environment of an application container (api, worker, celery, migrate, jobs).
Bir uygulama kapsayıcısının ortamı. Args: root, name, svc.
*/}}
{{- define "finflow.appEnv" -}}
{{- $root := .root }}{{ $name := .name }}{{ $svc := .svc }}
envFrom:
  - configMapRef: { name: finflow-config }
env:
  - { name: SERVICE_NAME, value: {{ if eq $name "gateway" }}gateway{{ else }}{{ $name }}-service{{ end }} }
  - { name: PORT, value: {{ $svc.port | quote }} }
  - { name: WEB_CONCURRENCY, value: {{ default $root.Values.defaults.webConcurrency $svc.webConcurrency | quote }} }
  - name: INTERNAL_API_TOKEN
    valueFrom: { secretKeyRef: { name: {{ include "finflow.secretName" $root }}, key: internal-api-token } }
{{- if eq $svc.kind "django" }}
  - name: DJANGO_SECRET_KEY
    valueFrom: { secretKeyRef: { name: {{ include "finflow.secretName" $root }}, key: {{ $name }}-secret-key } }
  - { name: DJANGO_ALLOWED_HOSTS, value: "*" }
{{- end }}
{{- if eq $name "identity" }}
  - name: JWT_PRIVATE_KEY
    valueFrom: { secretKeyRef: { name: {{ include "finflow.secretName" $root }}, key: jwt-private-key } }
  - { name: JWT_AUTOGENERATE_KEYS, value: "false" }
  - name: DEMO_USER_PASSWORD
    valueFrom: { secretKeyRef: { name: {{ include "finflow.secretName" $root }}, key: demo-user-password } }
{{- with $root.Values.oidc }}{{ if .enabled }}
  - { name: OIDC_ENABLED, value: "true" }
  - { name: OIDC_PROVIDER_NAME, value: {{ .providerName | quote }} }
  - { name: OIDC_ISSUER, value: {{ .issuer | quote }} }
  - { name: OIDC_INTERNAL_URL, value: {{ .internalUrl | quote }} }
  - { name: OIDC_CLIENT_ID, value: {{ .clientId | quote }} }
  - { name: OIDC_REDIRECT_URIS, value: {{ default (printf "https://%s/auth/callback" $root.Values.ingress.host) .redirectUris | quote }} }
  - { name: OIDC_ROLE_MAPPING, value: {{ .roleMapping | quote }} }
  - name: OIDC_CLIENT_SECRET
    valueFrom: { secretKeyRef: { name: {{ include "finflow.secretName" $root }}, key: oidc-client-secret } }
{{- end }}{{ end }}
{{- end }}
{{- if $svc.celery }}
  - { name: CELERY_BROKER_URL, value: "redis://redis:6379/{{ $svc.celeryDb }}" }
{{- end }}
{{- if $svc.database }}
{{- if eq $root.Values.profile "operators" }}
  # CloudNativePG creates finflow-<svc>-db-app with the owner's credentials. / Sahip kimlik bilgileri.
  - name: DB_USER
    valueFrom: { secretKeyRef: { name: finflow-{{ $name }}-db-app, key: username } }
  - name: DB_PASSWORD
    valueFrom: { secretKeyRef: { name: finflow-{{ $name }}-db-app, key: password } }
{{- else }}
  - { name: DB_USER, value: {{ $name }}_svc }
  - name: DB_PASSWORD
    valueFrom: { secretKeyRef: { name: {{ include "finflow.secretName" $root }}, key: {{ $name }}-db-password } }
{{- end }}
  - name: DATABASE_URL
    value: "{{ if eq $svc.kind "fastapi" }}postgresql+psycopg{{ else }}postgresql{{ end }}://$(DB_USER):$(DB_PASSWORD)@{{ include "finflow.dbHost" (dict "root" $root "name" $name) }}:5432/finflow_{{ $name }}"
{{- end }}
{{- range $k, $v := $svc.env }}
  - { name: {{ $k }}, value: {{ $v | quote }} }
{{- end }}
{{- end }}

{{/* Pod annotations that mesh a workload (mTLS). / Bir iş yükünü ağa katan pod ek açıklamaları. */}}
{{- define "finflow.meshAnnotations" -}}
{{- if .Values.mesh.linkerd }}
linkerd.io/inject: enabled
{{- end }}
{{- end }}

{{- define "finflow.securityContext" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  allowPrivilegeEscalation: false
  capabilities: { drop: [ALL] }
  seccompProfile: { type: RuntimeDefault }
{{- end }}

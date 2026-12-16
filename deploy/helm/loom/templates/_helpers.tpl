{{/* Common names and labels */}}
{{- define "loom.fullname" -}}
{{- if contains "loom" .Release.Name -}}{{ .Release.Name | trunc 40 | trimSuffix "-" }}{{- else -}}{{ printf "%s-loom" .Release.Name | trunc 40 | trimSuffix "-" }}{{- end -}}
{{- end -}}

{{- define "loom.name" -}}
{{ include "loom.fullname" .root }}-{{ .component }}
{{- end -}}

{{- define "loom.labels" -}}
app.kubernetes.io/name: loom
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
app.kubernetes.io/part-of: loom
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version }}
{{- end -}}

{{- define "loom.selectorLabels" -}}
app.kubernetes.io/name: loom
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "loom.image" -}}
{{ .repository }}:{{ .tag }}
{{- end -}}

{{- define "loom.secretName" -}}
{{- if .Values.secrets.existingSecret -}}{{ .Values.secrets.existingSecret }}{{- else -}}{{ include "loom.fullname" . }}-secrets{{- end -}}
{{- end -}}

{{/* env entry from the shared secret: (dict "root" $ "name" "ENV" "key" "secret-key") */}}
{{- define "loom.secretEnv" -}}
- name: {{ .name }}
  valueFrom:
    secretKeyRef:
      name: {{ include "loom.secretName" .root }}
      key: {{ .key }}
{{- end -}}

{{/* Public URLs */}}
{{- define "loom.scheme" -}}
{{- if .Values.global.tls.enabled -}}https{{- else -}}http{{- end -}}
{{- end -}}

{{- define "loom.host" -}}
{{ required (printf "hosts.%s is required" .name) (index .root.Values.hosts .name) }}.{{ .root.Values.global.baseDomain }}
{{- end -}}

{{- define "loom.url" -}}
{{ include "loom.scheme" .root }}://{{ include "loom.host" . }}{{ with .root.Values.global.publicPort }}:{{ . }}{{ end }}
{{- end -}}

{{- define "loom.issuerUrl" -}}
{{ include "loom.url" (dict "root" . "name" "auth") }}/realms/{{ .Values.keycloak.realm }}
{{- end -}}

{{/* Data service endpoints */}}
{{- define "loom.postgresHost" -}}
{{- if .Values.postgres.enabled -}}{{ include "loom.name" (dict "root" . "component" "postgres") }}{{- else -}}{{ required "postgres.external.host is required when postgres.enabled=false" .Values.postgres.external.host }}{{- end -}}
{{- end -}}

{{- define "loom.postgresPort" -}}
{{- if .Values.postgres.enabled -}}5432{{- else -}}{{ .Values.postgres.external.port }}{{- end -}}
{{- end -}}

{{- define "loom.postgresSslQuery" -}}
{{- if not .Values.postgres.enabled -}}?sslmode={{ .Values.postgres.external.sslmode }}{{- end -}}
{{- end -}}

{{- define "loom.valkeyHost" -}}
{{- if .Values.valkey.enabled -}}{{ include "loom.name" (dict "root" . "component" "valkey") }}{{- else -}}{{ required "valkey.external.host is required when valkey.enabled=false" .Values.valkey.external.host }}{{- end -}}
{{- end -}}

{{- define "loom.valkeyPort" -}}
{{- if .Values.valkey.enabled -}}6379{{- else -}}{{ .Values.valkey.external.port }}{{- end -}}
{{- end -}}

{{- define "loom.litellmUrl" -}}
http://{{ include "loom.name" (dict "root" . "component" "litellm") }}:4000
{{- end -}}

{{- define "loom.langfuseInternalUrl" -}}
http://{{ include "loom.name" (dict "root" . "component" "langfuse-web") }}:3000
{{- end -}}

{{- define "loom.ollamaUrl" -}}
{{- if eq .Values.models.ollama.mode "cluster" -}}http://{{ include "loom.name" (dict "root" . "component" "ollama") }}:11434{{- else -}}{{ .Values.models.ollama.hostUrl }}{{- end -}}
{{- end -}}

{{- define "loom.vllmUrl" -}}
{{- if eq .Values.models.vllm.mode "cluster" -}}http://{{ include "loom.name" (dict "root" . "component" "vllm") }}:8000/v1{{- else -}}{{ .Values.models.vllm.hostUrl }}{{- end -}}
{{- end -}}

{{/* Pod-level security context and pull secrets */}}
{{- define "loom.podSecurity" -}}
{{- with .Values.global.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "loom.storageClass" -}}
{{- with .Values.global.storageClass }}
storageClassName: {{ . }}
{{- end }}
{{- end -}}

{{/* Ingress: (dict "root" $ "name" "studio" "service" "svc" "port" 4180) */}}
{{- define "loom.ingress" -}}
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: {{ include "loom.name" (dict "root" .root "component" .name) }}
  labels:
    {{- include "loom.labels" (dict "root" .root "component" .name) | nindent 4 }}
  {{- with .root.Values.ingress.annotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
spec:
  {{- with .root.Values.ingress.className }}
  ingressClassName: {{ . }}
  {{- end }}
  {{- if .root.Values.global.tls.enabled }}
  tls:
    - hosts: [{{ include "loom.host" (dict "root" .root "name" .name) | quote }}]
      {{- with .root.Values.global.tls.secretName }}
      secretName: {{ . }}
      {{- end }}
  {{- end }}
  rules:
    - host: {{ include "loom.host" (dict "root" .root "name" .name) | quote }}
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: {{ .service }}
                port:
                  number: {{ .port }}
{{- end -}}

{{/* Theme ConfigMap name and a checksum that restarts pods when it changes */}}
{{- define "loom.themeConfigMap" -}}
{{- if .Values.theme.existingConfigMap -}}{{ .Values.theme.existingConfigMap }}{{- else -}}{{ include "loom.fullname" . }}-theme{{- end -}}
{{- end -}}

{{- define "loom.themeChecksum" -}}
{{- if .Values.theme.existingConfigMap -}}
{{ .Values.theme.existingConfigMap | sha256sum }}
{{- else -}}
{{ (.Files.Glob "theme/*.{css,js,svg}").AsConfig | sha256sum }}
{{- end -}}
{{- end -}}

{{/* Platform API (admin console backend) */}}
{{- define "loom.platformUrl" -}}
http://{{ include "loom.name" (dict "root" . "component" "platform-api") }}:8080
{{- end -}}

{{- define "loom.platformEnabled" -}}
{{- if and .Values.platform.enabled .Values.litellm.enabled .Values.keycloak.enabled -}}true{{- end -}}
{{- end -}}

{{/*
Starter gateway setup for the Platform API, from .Values.models: one server per
enabled provider, the aliases and their fallbacks. Applied once; after that
the admin console owns the gateway's models.
*/}}
{{- define "loom.gatewaySeed" -}}
{{- $m := .Values.models }}
{{- $servers := list }}
{{- $active := dict }}
{{- if ne $m.ollama.mode "disabled" }}
{{- $servers = append $servers (dict "id" "ollama" "name" (ternary "Ollama (in the cluster)" "Ollama (on this machine)" (eq $m.ollama.mode "cluster")) "kind" "ollama" "url" (include "loom.ollamaUrl" .)) }}
{{- end }}
{{- if ne $m.vllm.mode "disabled" }}
{{- $servers = append $servers (dict "id" "vllm" "name" (ternary "vLLM (in the cluster)" "vLLM (on this machine)" (eq $m.vllm.mode "cluster")) "kind" "openai" "url" (include "loom.vllmUrl" .)) }}
{{- end }}
{{- if .Values.platform.managedVllm }}
{{- $servers = append $servers (dict "id" "vllm-cluster" "name" "vLLM on this cluster" "kind" "vllm-managed" "url" "") }}
{{- end }}
{{- $aliases := list }}
{{- range $a := $m.aliases }}
{{- if ne (index $m $a.provider).mode "disabled" }}
{{- $aliases = append $aliases (dict "name" $a.name "type" $a.type "server" $a.provider "model" $a.model "description" ($a.description | default "")) }}
{{- $_ := set $active $a.name true }}
{{- end }}
{{- end }}
{{- $fallbacks := list }}
{{- range $f := $m.fallbacks }}
{{- if hasKey $active $f.alias }}
{{- $to := list }}
{{- range $f.to }}{{- if hasKey $active . }}{{- $to = append $to . }}{{- end }}{{- end }}
{{- $fallbacks = append $fallbacks (dict "alias" $f.alias "to" $to) }}
{{- end }}
{{- end }}
{{- dict "servers" $servers "aliases" $aliases "fallbacks" $fallbacks | toJson }}
{{- end -}}

{{/* Connector Hub */}}
{{- define "loom.connectorsEnabled" -}}
{{- if and (include "loom.platformEnabled" .) .Values.connectors.enabled -}}true{{- end -}}
{{- end -}}

{{- define "loom.connectorsUrl" -}}
http://{{ include "loom.name" (dict "root" . "component" "connectors") }}:8080
{{- end -}}

{{/*
Starter connections to the mock SaaS systems (JSON for LOOM_CONNECTORS_SEED).
Demo credentials only; they are documented in platform-api/loom_platform/mock_saas.py.
*/}}
{{- define "loom.connectorsSeed" -}}
{{- $c := .Values.connectors -}}
{{- if and $c.enabled $c.mockSaas.enabled $c.mockSaas.seedConnections -}}
{{- $m := printf "http://%s:8080" (include "loom.name" (dict "root" . "component" "mock-saas")) -}}
{{- $demo := dict "client_id" "loom-demo" "client_secret" "loom-demo-secret" -}}
{{- list
  (dict "type" "microsoft-graph" "name" "Entra ID (demo)" "settings" (merge (dict "tenant_id" "acme" "graph_url" (printf "%s/graph" $m) "login_url" (printf "%s/entra" $m)) $demo))
  (dict "type" "servicenow" "name" "ServiceNow (demo)" "settings" (merge (dict "instance_url" (printf "%s/servicenow" $m) "auth" "oauth2_client_credentials") $demo))
  (dict "type" "workday" "name" "Workday (demo)" "settings" (merge (dict "host" (printf "%s/workday" $m) "tenant" "acme" "auth" "oauth2_refresh_token" "refresh_token" "demo-refresh-token" "allowed_reports" "lmcneil/Headcount_by_Org") $demo))
  (dict "type" "salesforce" "name" "Salesforce (demo)" "settings" (merge (dict "login_url" (printf "%s/salesforce" $m)) $demo))
  (dict "type" "mcp" "name" "Status page (demo MCP)" "settings" (dict "url" (printf "%s/mcp" $m) "auth" "bearer" "token" "demo-mcp-token"))
  | toJson -}}
{{- else -}}
[]
{{- end -}}
{{- end -}}

{{/* Observability (templates/observability.yaml) */}}
{{- define "loom.otelEnabled" -}}
{{- if .Values.observability.enabled -}}true{{- end -}}
{{- end -}}

{{/*
Your organisation's certificate authority (global.tls.caSecret), mounted at
/etc/loom-ca/ca.crt for components that call the sign-in address over HTTPS.
*/}}
{{- define "loom.caMount" -}}
{{- if .Values.global.tls.caSecret }}
- name: loom-ca
  mountPath: /etc/loom-ca
  readOnly: true
{{- end }}
{{- end -}}

{{- define "loom.caVolume" -}}
{{- if .Values.global.tls.caSecret }}
- name: loom-ca
  secret:
    secretName: {{ .Values.global.tls.caSecret | quote }}
    items: [{ key: ca.crt, path: ca.crt }]
{{- end }}
{{- end -}}

{{- define "loom.otelCollector" -}}
{{ include "loom.name" (dict "root" . "component" "otel-collector") }}
{{- end -}}

{{- define "loom.otelEndpoint" -}}
http://{{ include "loom.otelCollector" . }}:4318
{{- end -}}

{{/* tier >= minimal: Prometheus, Alertmanager, Grafana */}}
{{- define "loom.otelMetricsStack" -}}
{{- if and .Values.observability.enabled (has .Values.observability.tier (list "minimal" "standard")) -}}true{{- end -}}
{{- end -}}

{{/* tier standard: + Loki and Tempo */}}
{{- define "loom.otelFullStack" -}}
{{- if and .Values.observability.enabled (eq .Values.observability.tier "standard") -}}true{{- end -}}
{{- end -}}

{{/* Standard OTel SDK environment for a Posterra service: (dict "root" $ "service" "loom-x" ["semconv" "http"]) */}}
{{- define "loom.otelEnv" -}}
{{- if .root.Values.observability.enabled }}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ include "loom.otelEndpoint" .root | quote }}
- name: OTEL_EXPORTER_OTLP_PROTOCOL
  value: http/protobuf
- name: OTEL_SERVICE_NAME
  value: {{ .service | quote }}
- name: OTEL_RESOURCE_ATTRIBUTES
  value: {{ printf "service.namespace=loom,deployment.environment.name=%s" .root.Values.observability.environment | quote }}
- name: OTEL_PROPAGATORS
  value: tracecontext,baggage
- name: OTEL_SEMCONV_STABILITY_OPT_IN
  value: {{ .semconv | default "http,gen_ai_latest_experimental" | quote }}
{{- end }}
{{- end -}}

{{/* ClickHouse settings (templates/langfuse.yaml); the argument is the list of system logs to turn off. */}}
{{- define "loom.clickhouseConfig" -}}
<clickhouse>
    <logger>
        <level>warning</level>
        <size>100M</size>
        <count>3</count>
    </logger>
    {{- range . }}
    <{{ . }} remove="1"/>
    {{- end }}
    <part_log>
        <ttl>event_date + INTERVAL 30 DAY DELETE</ttl>
    </part_log>
</clickhouse>
{{- end }}

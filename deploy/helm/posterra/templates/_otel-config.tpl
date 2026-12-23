{{/* Base OpenTelemetry Collector config (templates/observability-collector.yaml) */}}
{{- define "posterra.otelCollectorConfig" -}}
{{- $o := .Values.observability }}
{{- $name := include "posterra.otelCollector" . }}
{{- $metricsStack := include "posterra.otelMetricsStack" . }}
{{- $fullStack := include "posterra.otelFullStack" . }}
{{- $prom := include "posterra.name" (dict "root" . "component" "prometheus") }}
{{- $loki := include "posterra.name" (dict "root" . "component" "loki") }}
{{- $tempo := include "posterra.name" (dict "root" . "component" "tempo") }}
{{- $langfuse := and $o.langfuseOtlp (include "posterra.on" (dict "root" . "addon" "langfuse")) }}
{{- $traceExporters := list "span_metrics" "forward/traces" }}
{{- if $fullStack }}{{- $traceExporters = prepend $traceExporters "otlp_http/tempo" }}{{- end }}
{{- $metricExporters := list "forward/metrics" }}
{{- if $metricsStack }}{{- $metricExporters = prepend $metricExporters "otlp_http/prometheus" }}{{- end }}
{{- $logExporters := list "forward/logs" }}
{{- if $fullStack }}{{- $logExporters = prepend $logExporters "otlp_http/loki" }}{{- end }}
{{- $extensions := list "health_check" }}
{{- if $o.collector.persistentQueue }}{{- $extensions = append $extensions "file_storage" }}{{- end }}
{{- if $langfuse }}{{- $extensions = append $extensions "basicauth/langfuse" }}{{- end }}
extensions:
  health_check:
    endpoint: 0.0.0.0:13133
  {{- if $o.collector.persistentQueue }}
  file_storage:
    directory: /var/lib/otelcol/queue
    create_directory: true
  {{- end }}
  {{- if $langfuse }}
  basicauth/langfuse:
    client_auth:
      username: ${env:LANGFUSE_PUBLIC_KEY}
      password: ${env:LANGFUSE_SECRET_KEY}
  {{- end }}

receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318
  # Pods that ask to be scraped (vLLM's own metrics: queue, KV cache, TTFT)
  prometheus:
    config:
      scrape_configs:
        - job_name: posterra-pods
          scrape_interval: 30s
          kubernetes_sd_configs:
            - role: pod
              namespaces:
                names: [{{ .Release.Namespace | quote }}]
          relabel_configs:
            - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_scrape]
              action: keep
              regex: "true"
            - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_path]
              action: replace
              target_label: __metrics_path__
              regex: (.+)
            - source_labels: [__address__, __meta_kubernetes_pod_annotation_prometheus_io_port]
              action: replace
              regex: ([^:]+)(?::\d+)?;(\d+)
              replacement: $$1:$$2
              target_label: __address__
            - source_labels: [__meta_kubernetes_pod_label_app_kubernetes_io_component]
              target_label: component
            - source_labels: [__meta_kubernetes_pod_name]
              target_label: pod

processors:
  memory_limiter:
    check_interval: 1s
    limit_percentage: 80
    spike_limit_percentage: 20
  k8sattributes:
    auth_type: serviceAccount
    filter:
      namespace: {{ .Release.Namespace | quote }}
    extract:
      metadata: [k8s.namespace.name, k8s.pod.name, k8s.deployment.name, k8s.statefulset.name, k8s.node.name]
    pod_association:
      - sources: [{from: resource_attribute, name: k8s.pod.ip}]
      - sources: [{from: connection}]
  resource/posterra:
    attributes:
      - key: service.namespace
        value: posterra
        action: insert
      - key: deployment.environment.name
        value: {{ $o.environment | quote }}
        action: insert
  # Ops pipeline: no prompt or response content, no tool data, no
  # credentials and no raw identities (docs/observability.md §10).
  attributes/no-content:
    actions:
      - pattern: ^(gen_ai\.(prompt|completion|input\.messages|output\.messages|system_instructions|tool\.call\.arguments|tool\.call\.result|tool\.definitions)|llm\.(input|output)_messages|input\.value|output\.value|traceloop\.entity\.(input|output))(\..*)?$
        action: delete
      - pattern: ^(http\.request\.header\.(authorization|cookie|x-api-key|api-key|x-posterra-internal-token)|url\.query|user\.(id|email|name|full_name)|enduser\..*|client\.address)$
        action: delete
      # The gateway (LiteLLM) puts request headers, IPs, user names and emails
      # in metadata.* and hidden_params; keep only key alias, team and spend.
      - pattern: ^metadata\.(user_api_key_user_id|user_api_key_user_email|user_api_key_end_user_id|user_api_key_customer_.*|requester_ip_address|user_agent|headers|requester_metadata|requester_custom_headers|spend_logs_metadata|user_api_key_auth_metadata|prompt_management_metadata|mcp_tool_call_metadata|vector_store_request_metadata|usage_object|end_user|user_api_key)$
        action: delete
      - key: hidden_params
        action: delete
  redaction/ops:
    allow_all_keys: true
    blocked_values:
      - "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}"
      - "\\b(?:\\d[ -]?){15,16}\\b"
      - "(?i)bearer\\s+[a-z0-9._~+/=-]{10,}"
      - "sk-[A-Za-z0-9_-]{16,}"
    summary: silent
  transform/redact-logs:
    error_mode: ignore
    log_statements:
      - context: log
        statements:
          - replace_pattern(body, "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}", "****")
          - replace_pattern(body, "(?i)bearer\\s+[a-z0-9._~+/=-]{10,}", "Bearer ****")
          - replace_pattern(body, "sk-[A-Za-z0-9_-]{16,}", "sk-****")
  batch:
    send_batch_size: 2048
    timeout: 5s

connectors:
  # RED metrics for every span (agent runs, model calls, tool calls),
  # computed before anything is sampled, so SLOs stay exact.
  span_metrics:
    histogram:
      explicit:
        buckets: [50ms, 100ms, 250ms, 500ms, 1s, 2s, 5s, 10s, 20s, 30s, 60s, 120s, 300s]
    dimensions:
      - name: gen_ai.operation.name
      - name: gen_ai.request.model
      - name: gen_ai.response.model
      - name: gen_ai.provider.name
      - name: flow_id
      - name: posterra.agent.id
      - name: posterra.workspace.id
      - name: posterra.connection.id
      - name: posterra.connector.action
      - name: posterra.connector.outcome
      - name: metadata.user_api_key_alias
      # Gateway alias (gen_ai.request.model is the real model behind it)
      - name: litellm.model_group
    exclude_dimensions: [span.kind]
    metrics_flush_interval: 30s
  forward/traces: {}
  forward/metrics: {}
  forward/logs: {}

exporters:
  nop: {}
  {{- if $metricsStack }}
  otlp_http/prometheus:
    metrics_endpoint: http://{{ $prom }}:9090/api/v1/otlp/v1/metrics
    tls: {insecure: true}
  {{- end }}
  {{- if $fullStack }}
  otlp_http/tempo:
    endpoint: http://{{ $tempo }}:4318
    tls: {insecure: true}
  otlp_http/loki:
    endpoint: http://{{ $loki }}:3100/otlp
    tls: {insecure: true}
  {{- end }}
  {{- if $langfuse }}
  otlp_http/langfuse:
    traces_endpoint: {{ include "posterra.langfuseInternalUrl" . }}/api/public/otel/v1/traces
    auth:
      authenticator: basicauth/langfuse
  {{- end }}

service:
  extensions: {{ $extensions | toJson }}
  telemetry:
    logs:
      level: info
      encoding: json
    metrics:
      level: normal
      readers:
        - pull:
            exporter:
              prometheus:
                host: 0.0.0.0
                port: 8888
  pipelines:
    traces/ops:
      receivers: [otlp]
      processors: [memory_limiter, k8sattributes, resource/posterra, attributes/no-content, redaction/ops, batch]
      exporters: {{ $traceExporters | toJson }}
    metrics/ops:
      receivers: [otlp, prometheus, span_metrics]
      processors: [memory_limiter, k8sattributes, resource/posterra, attributes/no-content, batch]
      exporters: {{ $metricExporters | toJson }}
    logs/ops:
      receivers: [otlp]
      processors: [memory_limiter, k8sattributes, resource/posterra, attributes/no-content, redaction/ops, transform/redact-logs, batch]
      exporters: {{ $logExporters | toJson }}
    {{- if $langfuse }}
    # Content pipeline: in-cluster Langfuse only, with prompts.
    traces/content:
      receivers: [otlp]
      processors: [memory_limiter, resource/posterra, batch]
      exporters: [otlp_http/langfuse]
    {{- end }}
    # AIOps destinations (destinations.yaml) read from the forward
    # connectors too. These keep the connectors in use when there are none.
    traces/destinations:
      receivers: [forward/traces]
      exporters: [nop]
    metrics/destinations:
      receivers: [forward/metrics]
      exporters: [nop]
    logs/destinations:
      receivers: [forward/logs]
      exporters: [nop]
{{- end -}}

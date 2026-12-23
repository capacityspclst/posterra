#!/usr/bin/env bash
# Validate the observability stack's configuration with the real tools, at the
# versions the chart pins (docs/observability.md, Implementation status):
#   - the collector config for each tier, merged with an overlay holding one
#     destination of every type (otelcol-contrib validate)
#   - Prometheus config and rules, rule unit tests (promtool)
#   - Alertmanager config (amtool)
# Needs helm, curl, and python3 with PyYAML and the platform-api package installed.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CHART="$ROOT/deploy/helm/posterra"
WORK=${WORK:-$(mktemp -d)}
BIN="$WORK/bin"
KUBE_VER=${KUBE_VER:-1.33.0}
mkdir -p "$BIN"

pinned() { # pinned <values key> -> image tag
  python3 - "$CHART/values.yaml" "$1" <<'PY'
import sys, yaml
v = yaml.safe_load(open(sys.argv[1]))["observability"]
print(str(v[sys.argv[2]]["image"]["tag"]).lstrip("v"))
PY
}

ARCH=amd64
OTEL=$(pinned collector)
PROM=$(pinned prometheus)
AM=$(pinned alertmanager)

fetch() { # fetch <url> <member> <dest>
  [ -x "$3" ] && return 0
  curl -fsSL "$1" | tar xz -C "$BIN" --strip-components="${4:-0}" "$2"
}
fetch "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v${OTEL}/otelcol-contrib_${OTEL}_linux_${ARCH}.tar.gz" otelcol-contrib "$BIN/otelcol-contrib"
fetch "https://github.com/prometheus/prometheus/releases/download/v${PROM}/prometheus-${PROM}.linux-${ARCH}.tar.gz" "prometheus-${PROM}.linux-${ARCH}/promtool" "$BIN/promtool" 1
fetch "https://github.com/prometheus/alertmanager/releases/download/v${AM}/alertmanager-${AM}.linux-${ARCH}.tar.gz" "alertmanager-${AM}.linux-${ARCH}/amtool" "$BIN/amtool" 1

python3 "$ROOT/scripts/observability_overlay.py" "$WORK"
echo "{}" > "$WORK/empty.yaml"

extract() { # extract <rendered> <configmap name> <key> <out>
  python3 - "$@" <<'PY'
import sys, yaml
src, name, key, out = sys.argv[1:]
for d in yaml.safe_load_all(open(src)):
    if d and d.get("kind") == "ConfigMap" and d["metadata"]["name"] == name:
        open(out, "w").write(d["data"][key]); break
else:
    sys.exit(f"{name} not found in {src}")
PY
}

for tier in off minimal standard; do
  out="$WORK/$tier.yaml"
  # Dashboards and traces are add-ons, off by default: turn them on to check their configuration.
  helm template posterra "$CHART" -n posterra --kube-version "$KUBE_VER" -f "$CHART/values-personal.yaml" \
    --set observability.enabled=true --set langfuse.enabled=true \
    --set observability.tier="$tier" --set observability.langfuseOtlp=true > "$out"
  extract "$out" posterra-otel-collector base.yaml "$WORK/base-$tier.yaml"
  for overlay in "$WORK/empty.yaml" "$WORK/overlay.json"; do
    echo "collector: tier $tier, overlay $(basename "$overlay")"
    (
      # shellcheck disable=SC1091
      . "$WORK/overlay.env"
      LANGFUSE_PUBLIC_KEY=pk LANGFUSE_SECRET_KEY=sk \
        "$BIN/otelcol-contrib" validate --config="$WORK/base-$tier.yaml" --config="$overlay"
    )
  done
done

extract "$WORK/standard.yaml" posterra-prometheus prometheus.yaml "$WORK/prometheus.yaml"
extract "$WORK/standard.yaml" posterra-prometheus-rules posterra-alerts.yaml "$WORK/rules.yaml"
extract "$WORK/standard.yaml" posterra-alertmanager alertmanager.yaml "$WORK/alertmanager.yaml"
sed -i "s#/etc/prometheus/rules/\*.yaml#$WORK/rules.yaml#" "$WORK/prometheus.yaml"
"$BIN/promtool" check config "$WORK/prometheus.yaml"
cp "$CHART/observability/rules/posterra-alerts.test.yaml" "$WORK/rules.test.yaml"
(cd "$WORK" && "$BIN/promtool" test rules rules.test.yaml)
"$BIN/amtool" check-config "$WORK/alertmanager.yaml"
for f in "$CHART"/observability/dashboards/*.json; do python3 -m json.tool "$f" > /dev/null; done
echo "observability configuration OK"

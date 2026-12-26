# Posterra developer shortcuts. Run `make help`.
CHART      := deploy/helm/posterra
NAMESPACE  ?= posterra
RELEASE    ?= posterra
KUBE_VER   ?= 1.33.0

.PHONY: help install up down purge status test lint template validate observability

help: ## Show targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS=":.*## "} {printf "  %-10s %s\n", $$1, $$2}'

install: ## Guided install for AKS, EKS, or a Linux VM
	@./deploy/install.sh

up: ## Create the local cluster and install Posterra (PROFILE=personal|dgx-spark, auto by default)
	./deploy/local/bootstrap.sh

down: ## Delete the local cluster (keeps data)
	./deploy/local/teardown.sh

purge: ## Delete the local cluster and its data
	./deploy/local/teardown.sh --purge

status: ## Show Posterra pods
	kubectl -n $(NAMESPACE) get pods,ingress

test: ## End-to-end check: sign-in, builder, gateway and a model call
	helm test $(RELEASE) -n $(NAMESPACE) --logs

lint: ## Lint the chart and scripts
	helm lint $(CHART) -f $(CHART)/values-personal.yaml
	helm lint $(CHART) -f $(CHART)/values-enterprise.yaml
	shellcheck deploy/install.sh deploy/get-posterra.sh deploy/local/*.sh

template: ## Render every profile into ./build
	@mkdir -p build
	helm template $(RELEASE) $(CHART) -n $(NAMESPACE) --kube-version $(KUBE_VER) -f $(CHART)/values-personal.yaml > build/personal.yaml
	helm template $(RELEASE) $(CHART) -n $(NAMESPACE) --kube-version $(KUBE_VER) -f $(CHART)/values-personal.yaml -f $(CHART)/values-dgx-spark.yaml > build/dgx-spark.yaml
	helm template $(RELEASE) $(CHART) -n $(NAMESPACE) --kube-version $(KUBE_VER) -f $(CHART)/values-enterprise.yaml > build/enterprise.yaml
	helm template $(RELEASE) $(CHART) -n $(NAMESPACE) --kube-version $(KUBE_VER) -f $(CHART)/ci/values-ci.yaml > build/ci.yaml
	helm template $(RELEASE) $(CHART) -n $(NAMESPACE) --kube-version $(KUBE_VER) -f $(CHART)/values-personal.yaml --set observability.enabled=true --set langfuse.enabled=true --set observability.tier=standard --set observability.langfuseOtlp=true > build/observability-standard.yaml

validate: template ## Validate rendered manifests against Kubernetes schemas
	kubeconform -strict -summary -kubernetes-version $(KUBE_VER) build/*.yaml

observability: ## Validate collector, Prometheus, Alertmanager and alert rules with the pinned tools
	KUBE_VER=$(KUBE_VER) ./scripts/validate_observability.sh


# Erina
AI incident-response agent for Kubernetes, secure by design. It diagnoses alerts through Prometheus, Loki and Tempo via MCP, proposes fixes that only run with human approval, and is red-teamed against prompt injection and tool abuse. Built with Pulumi, Argo CD, OpenTelemetry and Kyverno.

## Bootstrap

Pré-requisitos: `kind`, `kubectl`, `pnpm` e a [CLI do Pulumi](https://www.pulumi.com/docs/install/).

```sh
kind create cluster --name erina        # cluster local (contexto kind-erina)

cd infra
pnpm install
pulumi login --local                    # state em ~/.pulumi, sem conta na Pulumi Cloud
export PULUMI_CONFIG_PASSPHRASE=""      # a stack dev não guarda segredos
pulumi stack select dev --create
pulumi up                               # instala o Argo CD no namespace argocd
```

Acesso à UI do Argo CD:

```sh
kubectl -n argocd port-forward svc/argocd-server 8080:80
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
```

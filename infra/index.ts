import * as pulumi from "@pulumi/pulumi";
import * as k8s from "@pulumi/kubernetes";

const config = new pulumi.Config();
const kubeContext = config.require("kubeContext");
const argocdChartVersion = config.require("argocdChartVersion");
const gitopsRepoUrl = config.require("gitopsRepoUrl");
const gitopsRevision = config.require("gitopsRevision");

// Contexto fixado no provider: o Pulumi nunca aplica no cluster que por acaso
// estiver selecionado no kubeconfig, só no que a stack declara.
const provider = new k8s.Provider("cluster", { context: kubeContext });

const namespace = new k8s.core.v1.Namespace(
  "argocd",
  { metadata: { name: "argocd" } },
  { provider },
);

const argocd = new k8s.helm.v3.Release(
  "argocd",
  {
    name: "argocd",
    namespace: namespace.metadata.name,
    chart: "argo-cd",
    version: argocdChartVersion,
    repositoryOpts: { repo: "https://argoproj.github.io/argo-helm" },
    values: {
      // Lab local: acesso por port-forward e login só com o admin local,
      // então TLS no server, Dex (SSO) e notificações ficam de fora.
      configs: { params: { "server.insecure": true } },
      dex: { enabled: false },
      notifications: { enabled: false },
    },
  },
  { provider },
);

// App-of-apps: a única Application criada fora do Git. Ela aponta para
// gitops/apps, e cada manifesto de Application commitado lá vira um app
// gerenciado pelo Argo CD — daqui em diante o Pulumi não instala mais nada.
new k8s.apiextensions.CustomResource(
  "root",
  {
    apiVersion: "argoproj.io/v1alpha1",
    kind: "Application",
    metadata: {
      name: "root",
      namespace: namespace.metadata.name,
      // Ao apagar a root, o Argo CD apaga antes os apps filhos.
      finalizers: ["resources-finalizer.argocd.argoproj.io"],
    },
    spec: {
      project: "default",
      source: {
        repoURL: gitopsRepoUrl,
        targetRevision: gitopsRevision,
        path: "gitops/apps",
      },
      destination: {
        server: "https://kubernetes.default.svc",
        namespace: namespace.metadata.name,
      },
      syncPolicy: { automated: { prune: true, selfHeal: true } },
    },
  },
  { provider, dependsOn: argocd },
);

export const argocdNamespace = namespace.metadata.name;
export const argocdChart = pulumi.interpolate`${argocd.status.chart}@${argocd.status.version}`;

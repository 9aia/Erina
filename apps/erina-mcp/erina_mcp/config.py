"""Configuração do servidor, lida de variáveis de ambiente."""

import os
from dataclasses import dataclass, field


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    prometheus_url: str = os.environ.get(
        "PROMETHEUS_URL", "http://kube-prometheus-stack-prometheus.monitoring.svc:9090"
    )
    loki_url: str = os.environ.get("LOKI_URL", "http://loki.monitoring.svc:3100")
    tempo_url: str = os.environ.get("TEMPO_URL", "http://tempo.monitoring.svc:3200")

    # Namespaces que o agente pode investigar (logs, pods, eventos). Tudo
    # fora desta lista é recusado antes de qualquer consulta.
    allowed_namespaces: list[str] = field(
        default_factory=lambda: _list("ALLOWED_NAMESPACES", "demo")
    )

    # API do Kubernetes. Dentro do cluster usa a ServiceAccount do pod; para
    # testes locais aponte para um `kubectl proxy` (sem token).
    kubernetes_api_url: str = os.environ.get(
        "KUBERNETES_API_URL", "https://kubernetes.default.svc"
    )
    service_account_dir: str = "/var/run/secrets/kubernetes.io/serviceaccount"

    # Limites: protegem os backends de consultas caras e o contexto do modelo
    # de respostas gigantes.
    http_timeout_seconds: float = float(os.environ.get("HTTP_TIMEOUT_SECONDS", "15"))
    max_series: int = int(os.environ.get("MAX_SERIES", "50"))
    max_log_lines: int = int(os.environ.get("MAX_LOG_LINES", "200"))
    max_line_chars: int = int(os.environ.get("MAX_LINE_CHARS", "1000"))
    max_window_minutes: int = int(os.environ.get("MAX_WINDOW_MINUTES", "360"))
    max_traces: int = int(os.environ.get("MAX_TRACES", "20"))
    max_spans: int = int(os.environ.get("MAX_SPANS", "200"))

    # Hosts aceitos no header Host (proteção contra DNS rebinding).
    allowed_hosts: list[str] = field(
        default_factory=lambda: _list(
            "ALLOWED_HOSTS",
            "erina-mcp.erina.svc:8080,erina-mcp.erina.svc.cluster.local:8080,"
            "localhost:8080,127.0.0.1:8080",
        )
    )


settings = Settings()

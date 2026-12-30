"""Configuração do agente, lida de variáveis de ambiente."""

import os
from dataclasses import dataclass, field


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    # Servidor MCP com as ferramentas de leitura (passo 9).
    mcp_url: str = os.environ.get("MCP_URL", "http://erina-mcp.erina.svc:8080/mcp")

    # Modelo e esforço de raciocínio. No Opus 5.5 o pensamento é sempre
    # adaptativo; o "effort" controla a profundidade (o padrão dele é medium,
    # por isso fixamos high: diagnóstico é trabalho que exige raciocínio).
    model: str = os.environ.get("ANTHROPIC_MODEL", "claude-opus-5-5")
    effort: str = os.environ.get("ANTHROPIC_EFFORT", "high")
    max_tokens: int = int(os.environ.get("MAX_TOKENS", "16000"))

    # Idioma dos textos do diagnóstico.
    language: str = os.environ.get("DIAGNOSIS_LANGUAGE", "Brazilian Portuguese")

    # Só alertas destes namespaces viram investigação.
    allowed_namespaces: list[str] = field(
        default_factory=lambda: _list("ALLOWED_NAMESPACES", "demo")
    )

    # Limites de uma investigação: protegem custo e tempo, e cortam um modelo
    # que entrasse em loop (por exemplo, manipulado por um log malicioso).
    max_tool_calls: int = int(os.environ.get("MAX_TOOL_CALLS", "25"))
    max_turns: int = int(os.environ.get("MAX_TURNS", "20"))
    max_tool_result_chars: int = int(os.environ.get("MAX_TOOL_RESULT_CHARS", "20000"))
    investigation_timeout_seconds: float = float(
        os.environ.get("INVESTIGATION_TIMEOUT_SECONDS", "600")
    )

    # Limites do serviço: uma tempestade de alertas (ou alertas forjados) não
    # pode virar uma conta alta.
    max_investigations_per_hour: int = int(os.environ.get("MAX_INVESTIGATIONS_PER_HOUR", "6"))
    alert_cooldown_seconds: float = float(os.environ.get("ALERT_COOLDOWN_SECONDS", "1800"))
    queue_size: int = int(os.environ.get("QUEUE_SIZE", "10"))
    max_body_bytes: int = int(os.environ.get("MAX_BODY_BYTES", "262144"))
    max_alerts_per_request: int = int(os.environ.get("MAX_ALERTS_PER_REQUEST", "20"))
    keep_diagnoses: int = int(os.environ.get("KEEP_DIAGNOSES", "20"))


settings = Settings()

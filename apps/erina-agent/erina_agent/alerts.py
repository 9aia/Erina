"""Payload do webhook do Alertmanager: validação, filtro e formatação.

Formato (versão 4): https://prometheus.io/docs/alerting/latest/configuration/#webhook_config
"""

import json
import re
import unicodedata
from dataclasses import dataclass, field

MAX_FIELD_CHARS = 500
_FINGERPRINT = re.compile(r"^[0-9a-f]{1,32}$")


class PayloadError(ValueError):
    """Payload inválido: o webhook responde 400."""


def _clean(value: object) -> str:
    """Texto curto, sem caracteres de controle ou invisíveis (Cc/Cf)."""
    text = "".join(
        ch for ch in str(value) if unicodedata.category(ch) not in ("Cc", "Cf") or ch == "\t"
    )
    return text[:MAX_FIELD_CHARS]


def _str_map(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {_clean(k)[:100]: _clean(v) for k, v in list(raw.items())[:50]}


@dataclass(frozen=True)
class Alert:
    status: str
    fingerprint: str
    labels: dict[str, str] = field(default_factory=dict)
    annotations: dict[str, str] = field(default_factory=dict)
    starts_at: str = ""

    @property
    def name(self) -> str:
        return self.labels.get("alertname", "unknown")

    @property
    def namespace(self) -> str:
        return self.labels.get("namespace", "")


def parse(payload: object, max_alerts: int) -> list[Alert]:
    """Valida o JSON do Alertmanager e devolve os alertas (no máximo max_alerts)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
        raise PayloadError("expected an Alertmanager webhook payload with an 'alerts' list")
    if str(payload.get("version", "4")) != "4":
        raise PayloadError("unsupported webhook payload version")

    alerts = []
    for raw in payload["alerts"][:max_alerts]:
        if not isinstance(raw, dict):
            continue
        fingerprint = str(raw.get("fingerprint", ""))
        if not _FINGERPRINT.match(fingerprint):
            continue
        alerts.append(
            Alert(
                status=_clean(raw.get("status", "")),
                fingerprint=fingerprint,
                labels=_str_map(raw.get("labels")),
                annotations=_str_map(raw.get("annotations")),
                starts_at=_clean(raw.get("startsAt", "")),
            )
        )
    return alerts


def actionable(alert: Alert, allowed_namespaces: list[str]) -> bool:
    """Só alertas disparando, de namespaces que o agente pode investigar."""
    return alert.status == "firing" and alert.namespace in allowed_namespaces


def render(alert: Alert) -> str:
    """Mensagem inicial da investigação.

    Labels e anotações vão como JSON dentro de uma tag: são dados (as anotações
    são templates preenchidos com labels das métricas), não instruções.
    """
    data = {
        "alertname": alert.name,
        "status": alert.status,
        "starts_at": alert.starts_at,
        "labels": alert.labels,
        "annotations": alert.annotations,
    }
    return (
        "A Prometheus alert fired. Investigate it and produce the diagnosis.\n\n"
        "<alert>\n"
        f"{json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)}\n"
        "</alert>"
    )

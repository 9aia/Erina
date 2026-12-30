"""Montagem de LogQL e TraceQL a partir de parâmetros validados.

O agente nunca escreve a consulta. Ele escolhe namespace, app, texto etc.;
aqui esses valores são validados e escapados. Assim o filtro de namespace
está sempre presente e não pode ser removido nem contornado.
"""

import re

from erina_mcp import safety

_SERVICE = re.compile(r"^[A-Za-z0-9_.-]{1,63}$")
LEVELS = ("ERROR", "WARNING", "INFO")


def logql(
    namespace: str,
    app: str | None = None,
    pod: str | None = None,
    contains: str | None = None,
    level: str | None = None,
) -> str:
    selector = [f"namespace={safety.quote_logql(safety.namespace(namespace))}"]
    if app:
        selector.append(f"app={safety.quote_logql(safety.k8s_name(app, 'app'))}")
    if pod:
        # Nomes de pod podem ter até 253 caracteres; o formato DNS-1123
        # subdomain cobre o que importa aqui (letras, números, - e .).
        if not re.match(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$", pod):
            raise safety.ValidationError("invalid pod name")
        selector.append(f"pod={safety.quote_logql(pod)}")
    query = "{" + ", ".join(selector) + "}"
    if contains:
        query += f" |= {safety.quote_logql(contains)}"
    if level:
        if level not in LEVELS:
            raise safety.ValidationError(f"level must be one of {LEVELS}")
        query += f" | logfmt | level={safety.quote_logql(level)}"
    return query


def traceql(
    namespace: str,
    service: str | None = None,
    errors_only: bool = False,
    min_duration_ms: int | None = None,
) -> str:
    conditions = [
        f"resource.k8s.namespace.name = {safety.quote_logql(safety.namespace(namespace))}"
    ]
    if service:
        if not _SERVICE.match(service):
            raise safety.ValidationError("invalid service name")
        conditions.append(f"resource.service.name = {safety.quote_logql(service)}")
    if errors_only:
        conditions.append("status = error")
    if min_duration_ms is not None:
        safety.bounded(min_duration_ms, 1, 600_000, "min_duration_ms")
        conditions.append(f"duration > {min_duration_ms}ms")
    return "{ " + " && ".join(conditions) + " }"
